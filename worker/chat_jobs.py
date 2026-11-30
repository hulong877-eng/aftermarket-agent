"""worker 内的 chat job 消费与 reaper。"""
from __future__ import annotations

import asyncio
import logging
import time

from prometheus_client import Counter, Gauge, Histogram
from sqlalchemy import text

from services.chat.jobs import claim_job
from services.chat.store import add_message
from services.chat.turn import run_turn
from shared.db import session_factory

log = logging.getLogger("chat-jobs")
PENDING_JOBS = Gauge("chat_jobs_pending", "pending chat jobs")
JOB_DURATION = Histogram("chat_job_duration_seconds", "chat job duration",
                         buckets=(0.5, 1, 2, 3, 5, 8, 13, 21, 34))
FAILED_JOBS = Counter("chat_jobs_failed_total", "chat jobs failed")

FALLBACK = "抱歉，处理超时，已为您转人工"


async def _set_pending() -> None:
    async with session_factory()() as db:
        n = await db.scalar(text("SELECT count(*) FROM chat_jobs WHERE status = 'PENDING'"))
    PENDING_JOBS.set(int(n or 0))


async def consume_once() -> bool:
    async with session_factory()() as db:
        job = await claim_job(db)
    if not job:
        return False
    async with session_factory()() as db:
        row = (
            await db.execute(
                text("SELECT m.content, c.user_id FROM messages m "
                     "JOIN conversations c ON c.id = m.conversation_id "
                     "WHERE m.id = :m AND c.tenant_id = :t"),
                {"m": job["user_message_id"], "t": job["tenant_id"]},
            )
        ).mappings().first()
    if row is None:
        async with session_factory()() as db:
            await db.execute(
                text("UPDATE chat_jobs SET status = 'FAILED', error = 'user message missing', "
                     "finished_at = now(), updated_at = now() WHERE id = :id"),
                {"id": job["id"]},
            )
            await db.commit()
        FAILED_JOBS.inc()
        log.warning("chat job %s missing user message -> FAILED", job["id"])
        return True
    t0 = time.monotonic()
    try:
        out = await run_turn(str(job["conversation_id"]), str(job["tenant_id"]),
                             str(row["user_id"]), row["content"])
        async with session_factory()() as db:
            updated = await db.execute(
                text("UPDATE chat_jobs SET status = 'DONE', result_message_id = :m, "
                     "finished_at = now(), updated_at = now(), error = NULL "
                     "WHERE id = :id AND status = 'RUNNING'"),
                {"m": out.get("seq"), "id": job["id"]},
            )
            if updated.rowcount == 0:
                log.warning("chat job %s finished after reaper; keep FAILED", job["id"])
            await db.commit()
        JOB_DURATION.observe(time.monotonic() - t0)
        return True
    except Exception as e:  # noqa: BLE001 - 失败要落库并重试
        async with session_factory()() as db:
            if int(job["attempt"]) < 3:
                await db.execute(
                    text("UPDATE chat_jobs SET status = 'PENDING', error = :e, "
                         "updated_at = now() WHERE id = :id"),
                    {"e": str(e)[:500], "id": job["id"]},
                )
            else:
                await db.execute(
                    text("UPDATE chat_jobs SET status = 'FAILED', error = :e, "
                         "finished_at = now(), updated_at = now() WHERE id = :id"),
                    {"e": str(e)[:500], "id": job["id"]},
                )
                await db.commit()
                await add_message(job["tenant_id"], job["conversation_id"], "assistant",
                                  "抱歉，处理失败，已为您转人工", "bot")
                FAILED_JOBS.inc()
            await db.commit()
        log.warning("chat job %s failed: %s", job["id"], e)
        return True


async def chat_loop(stop: asyncio.Event) -> None:
    """最多 4 个 job 并发；claim 的 SKIP LOCKED 保证不会重复处理同一 job。"""
    while not stop.is_set():
        try:
            await _set_pending()
            results = await asyncio.gather(*(consume_once() for _ in range(4)))
            if not any(results):
                await asyncio.sleep(0.5)
        except Exception:  # noqa: BLE001
            log.exception("chat job loop error")
            await asyncio.sleep(1)


async def fail_disabled_pending() -> None:
    """CHAT_ASYNC=0：启动时把遗留 PENDING 标失败，避免静默堆积。"""
    async with session_factory()() as db:
        await db.execute(
            text("UPDATE chat_jobs SET status = 'FAILED', error = 'async disabled', "
                 "finished_at = now(), updated_at = now() WHERE status = 'PENDING'")
        )
        await db.commit()


async def reaper_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        await asyncio.sleep(60)
        try:
            async with session_factory()() as db:
                rows = (
                    await db.execute(
                        text("UPDATE chat_jobs SET status = 'FAILED', error = 'timeout', "
                             "finished_at = now(), updated_at = now() "
                             "WHERE status = 'RUNNING' AND started_at < now() - interval '180 seconds' "
                             "RETURNING id, tenant_id, conversation_id, started_at")
                    )
                ).mappings().all()
                await db.commit()
            for row in rows:
                async with session_factory()() as db:
                    already = await db.scalar(
                        text("SELECT 1 FROM messages WHERE conversation_id = :c "
                             "AND role = 'assistant' AND created_at >= :s LIMIT 1"),
                        {"c": row["conversation_id"], "s": row["started_at"]},
                    )
                if already:
                    log.warning("chat job %s reaped but assistant already exists", row["id"])
                    continue
                await add_message(row["tenant_id"], row["conversation_id"],
                                  "assistant", FALLBACK, "bot")
                FAILED_JOBS.inc()
                log.warning("chat job %s reaped", row["id"])
        except Exception:  # noqa: BLE001
            log.exception("chat job reaper error")
