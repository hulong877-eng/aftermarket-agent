"""worker：消费 stream:events，执行退款与通知；失败重试 3 次后进死信。"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import time

import httpx
import redis.asyncio as aioredis
from prometheus_client import Counter, Gauge, start_http_server
from sqlalchemy import text

from shared.config import get_settings
from shared.db import session_factory

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("worker")
STREAM = "stream:events"
GROUP = "worker"
CONSUMER = os.environ.get("HOSTNAME", "w1")
DEAD = "stream:dead"
DELAYED = "delayed:events"
REFUNDS = Counter("refund_results_total", "refund results", ["status"])
PENDING = Gauge("stream_pending_messages", "pending messages in stream:events")


def backoff_seconds(attempt: int) -> float:
    return float(min(2 ** attempt, 8))


def retry_at(now: float, attempt: int) -> float:
    return now + backoff_seconds(attempt)


class NonRetryable(Exception):
    """4xx 等不可重试错误：直接进死信，避免无效重试。"""


async def handle_refund(http: httpx.AsyncClient, ev: dict) -> None:
    s = get_settings()
    payload = ev["payload"]
    ticket_id = payload["ticket_id"]
    r = await http.post(
        f"{s.order_url}/internal/refunds",
        json={
            "ticket_id": ticket_id,
            "order_no": payload.get("order_no"),
            "amount": payload.get("amount"),
            "idem_key": payload.get("idem_key", f"refund:{ticket_id}"),
        },
        headers={"X-Internal-Token": s.internal_token, "X-Tenant-Id": ev["tenant_id"]},
    )
    if r.status_code >= 500 or r.status_code == 429:
        raise RuntimeError(f"order refund {r.status_code}")
    if r.status_code >= 400:
        raise NonRetryable(f"order refund {r.status_code}: {r.text[:200]}")
    r.raise_for_status()
    result = r.json()
    REFUNDS.labels(str(result.get("status", "UNKNOWN"))).inc()
    r = await http.post(
        f"{s.ticket_url}/internal/tickets/{ticket_id}/refund-result",
        json={"status": result["status"], "refund_id": result["refund_id"]},
        headers={"X-Internal-Token": s.internal_token, "X-Tenant-Id": ev["tenant_id"]},
    )
    if r.status_code >= 400:
        raise RuntimeError(f"ticket writeback {r.status_code}: {r.text[:200]}")


async def handle_notify(ev: dict) -> None:
    async with session_factory()() as db:
        await db.execute(
            text(
                "INSERT INTO notifications (tenant_id, ticket_id, event_type, channel, payload, status, sent_at) "
                "VALUES (:t, :tid, :e, 'mock', CAST(:p AS jsonb), 'SENT', now())"
            ),
            {
                "t": ev["tenant_id"],
                "tid": ev["payload"].get("ticket_id"),
                "e": ev["event_type"],
                "p": json.dumps(ev["payload"], ensure_ascii=False),
            },
        )
        await db.commit()


async def dispatch(http: httpx.AsyncClient, ev: dict) -> None:
    et = ev["event_type"]
    if et == "refund.requested":
        # 退款需要订单号：从 ticket 侧带过来，或在 payload 里补
        if not ev["payload"].get("order_no"):
            async with session_factory()() as db:
                row = (
                    await db.execute(
                        text("SELECT order_no FROM tickets WHERE id = :id AND tenant_id = :t"),
                        {"id": ev["payload"]["ticket_id"], "t": ev["tenant_id"]},
                    )
                ).first()
                if row:
                    ev["payload"]["order_no"] = row[0]
        await handle_refund(http, ev)
    elif et == "notify.requested":
        await handle_notify(ev)
    else:
        log.info("skip event %s", et)


async def mark_refund_failed(http: httpx.AsyncClient, ev: dict, error: str) -> None:
    """重试耗尽后回写失败状态，让工单进入 REFUND_FAILED（可转人工）。"""
    s = get_settings()
    try:
        await http.post(
            f"{s.ticket_url}/internal/tickets/{ev['payload']['ticket_id']}/refund-result",
            json={"status": "FAILED", "error": error[:200]},
            headers={"X-Internal-Token": s.internal_token, "X-Tenant-Id": ev["tenant_id"]},
            timeout=5.0,
        )
        REFUNDS.labels("FAILED").inc()
        log.info("marked ticket %s REFUND_FAILED", ev["payload"]["ticket_id"])
    except Exception:
        log.exception("mark refund failed error")


async def process(r: aioredis.Redis, http: httpx.AsyncClient, msg_id: str, fields: dict) -> None:
    ev = {
        "event_id": fields["event_id"],
        "tenant_id": fields["tenant_id"],
        "aggregate_id": fields["aggregate_id"],
        "event_type": fields["event_type"],
        "payload": json.loads(fields["payload"]),
    }
    try:
        async with session_factory()() as db:
            seen = (
                await db.execute(
                    text("SELECT 1 FROM consumed_events WHERE event_id = :id"),
                    {"id": ev["event_id"]},
                )
            ).first()
        if seen:
            await r.xack(STREAM, GROUP, msg_id)
            return

        await dispatch(http, ev)

        async with session_factory()() as db:
            await db.execute(
                text("INSERT INTO consumed_events (event_id, consumer) VALUES (:id, :c) ON CONFLICT DO NOTHING"),
                {"id": ev["event_id"], "c": CONSUMER},
            )
            await db.commit()
        await r.xack(STREAM, GROUP, msg_id)
    except NonRetryable as e:
        await r.xadd(DEAD, {**fields, "error": str(e)[:500]})
        await r.xack(STREAM, GROUP, msg_id)
        log.error("event %s non-retryable -> dead: %s", ev["event_id"], e)
    except Exception as e:
        attempts = await r.hincrby(f"attempts:{ev['event_id']}", "n", 1)
        log.warning("event %s failed (attempt %s): %s", ev["event_id"], attempts, e)
        if attempts >= 3:
            if ev["event_type"] == "refund.requested":
                await mark_refund_failed(http, ev, str(e))
            await r.xadd(DEAD, {**fields, "error": str(e)[:500]})
            await r.xack(STREAM, GROUP, msg_id)
            log.error("event %s -> dead letter", ev["event_id"])
        else:
            # 第 1 次重投 2 秒、第 2 次 4 秒，第 3 次进死信
            score = retry_at(time.time(), attempts)
            await r.zadd(DELAYED, {json.dumps(fields, ensure_ascii=False): score})
            await r.xack(STREAM, GROUP, msg_id)


async def requeue_due(r) -> int:
    """把 ZSET 里到期的重试消息搬回 stream；不阻塞主循环。"""
    now = time.time()
    payloads = await r.zrangebyscore(DELAYED, "-inf", now, start=0, num=10)
    moved = 0
    for payload in payloads:
        # 先 ZREM 再 XADD：极小概率在两步之间崩溃会丢一条重试消息，
        # 由对账任务兜底；换来的是一定不会重复投递。
        # 反过来（先投后删）在双副本下必然重复，而且重复会真的打下游。
        if not await r.zrem(DELAYED, payload):
            continue  # 已被别的副本抢走
        try:
            fields = json.loads(payload)
        except json.JSONDecodeError:
            log.error("delayed payload 非法 JSON，已丢弃: %s", payload[:200])
            continue
        try:
            await r.xadd(STREAM, fields)
        except Exception:  # noqa: BLE001
            # ZREM 已经成功，这条重试消息已丢失；只能靠对账任务兜底，不能留在 ZSET 重试
            log.exception("delayed payload 重新入队失败（消息已从 ZSET 移除，靠对账兜底）")
            continue
        moved += 1
    return moved


async def reclaim(r, http: httpx.AsyncClient) -> None:
    """认领闲置 pending 消息，避免 consumer 名变化后消息永久卡在 PEL。"""
    start = "0-0"
    while True:
        try:
            res = await r.xautoclaim(STREAM, GROUP, CONSUMER, 60_000, start_id=start, count=10)
        except Exception as e:
            if "NOGROUP" not in str(e):
                log.exception("xautoclaim failed")
            return
        next_id, messages = res[0], res[1]
        for msg_id, fields in messages:
            if fields:
                log.warning("reclaimed pending %s", msg_id)
                await process(r, http, msg_id, fields)
        if not messages or str(next_id) in ("0-0", "0"):
            return
        start = next_id


async def drain(tasks: list[asyncio.Task], timeout: float = 25.0) -> int:
    """等待后台任务自然结束；超时才取消，返回剩余数量。"""
    if not tasks:
        return 0
    done, pending = await asyncio.wait(tasks, timeout=timeout)
    for task in pending:
        task.cancel()
    await asyncio.gather(*done, *pending, return_exceptions=True)
    return len(pending)


async def main() -> None:
    s = get_settings()
    r = aioredis.from_url(s.redis_url, decode_responses=True)
    try:
        await r.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    except Exception as e:
        if "BUSYGROUP" not in str(e):
            raise
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda *_: stop.set())
        except Exception:
            pass

    start_http_server(int(os.environ.get("WORKER_METRICS_PORT", "9101")))
    log.info("worker started")
    from worker.chat_jobs import chat_loop, fail_disabled_pending, reaper_loop

    tasks = [asyncio.create_task(reaper_loop(stop))]
    if s.chat_async:
        tasks.append(asyncio.create_task(chat_loop(stop)))
    else:
        await fail_disabled_pending()
    last_reclaim = 0.0
    last_pending = 0.0
    async with httpx.AsyncClient(timeout=5.0) as http:
        while not stop.is_set():
            now = time.monotonic()
            if now - last_reclaim > 30:
                await reclaim(r, http)
                last_reclaim = now
            if now - last_pending > 15:
                try:
                    info = await r.xpending(STREAM, GROUP)
                    PENDING.set(int(info.get("pending", 0)) if isinstance(info, dict) else int(info[0]))
                except Exception:  # noqa: BLE001 - 指标失败不影响消费
                    pass
                last_pending = now
            try:
                await requeue_due(r)
            except Exception:  # noqa: BLE001
                log.exception("delayed requeue loop failed")
            try:
                resp = await r.xreadgroup(GROUP, CONSUMER, {STREAM: ">"}, count=10, block=1000)
            except Exception as e:
                if "NOGROUP" in str(e):
                    # 流或消费组被清空（例如重置演示数据）后自动重建
                    try:
                        await r.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
                    except Exception:
                        pass
                    continue
                log.exception("xreadgroup failed")
                await asyncio.sleep(1)
                continue
            if not resp:
                continue
            for _stream, messages in resp:
                for msg_id, fields in messages:
                    await process(r, http, msg_id, fields)
    log.info("draining: %d tasks", len(tasks))
    remaining = await drain(tasks)
    log.info("drained, remaining=%d", remaining)
    await r.aclose()


if __name__ == "__main__":
    asyncio.run(main())
