"""order 业务层：订单/物流读取、退款、支付回调。"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import date

from sqlalchemy import text

from shared.db import tenant_session
from shared.errors import AppError, Code
from shared.limits import client as redis_client
from shared.webhook import should_apply

CHAOS_KEY = "chaos:order"


async def set_chaos(mode: str, duration: int) -> dict:
    if mode not in {"off", "timeout", "error", "slow"}:
        raise AppError(Code.INVALID_ARGUMENT, "mode 必须是 off/timeout/error/slow")
    r = redis_client()
    if mode == "off" or duration <= 0:
        await r.delete(CHAOS_KEY)
    else:
        await r.set(CHAOS_KEY, json.dumps({"mode": mode, "until": time.time() + duration}),
                    ex=duration)
    return {"mode": mode, "duration": duration}


async def chaos_state() -> dict:
    raw = await redis_client().get(CHAOS_KEY)
    if not raw:
        return {"mode": "off"}
    data = json.loads(raw)
    if time.time() > float(data["until"]):
        return {"mode": "off"}
    return data


async def _maybe_fail() -> None:
    data = await chaos_state()
    mode = data["mode"]
    if mode == "off":
        return
    if mode == "timeout":
        await asyncio.sleep(10)
    elif mode == "slow":
        await asyncio.sleep(2)
    elif mode == "error":
        raise AppError(Code.UPSTREAM_UNAVAILABLE, "order 服务故障注入")


async def get_order(tenant_id: str, order_no: str) -> dict:
    await _maybe_fail()
    async with tenant_session(tenant_id) as db:
        row = (
            await db.execute(
                text("SELECT order_no, status, amount, refunded_total, created_at "
                     "FROM orders WHERE tenant_id = :t AND order_no = :no"),
                {"t": tenant_id, "no": order_no},
            )
        ).mappings().first()
    if row is None:
        raise AppError(Code.NOT_FOUND, "订单不存在")
    data = dict(row)
    if data.get("created_at"):
        data["created_at"] = data["created_at"].isoformat()
    return data


async def get_shipment(tenant_id: str, order_no: str) -> dict:
    await _maybe_fail()
    async with tenant_session(tenant_id) as db:
        row = (
            await db.execute(
                text("SELECT carrier, tracking_no, status, updated_at "
                     "FROM shipments WHERE tenant_id = :t AND order_no = :no"),
                {"t": tenant_id, "no": order_no},
            )
        ).mappings().first()
    if row is None:
        raise AppError(Code.NOT_FOUND, "物流信息不存在")
    data = dict(row)
    if data.get("updated_at"):
        data["updated_at"] = data["updated_at"].isoformat()
    return data


async def create_refund(tenant_id: str, ticket_id: str, amount: float,
                        idem_key: str, order_no: str | None = None) -> dict:
    async with tenant_session(tenant_id) as db:
        existing = (
            await db.execute(
                text("SELECT id, status, amount, provider_ref FROM refunds "
                     "WHERE tenant_id = :t AND idem_key = :k"),
                {"t": tenant_id, "k": idem_key},
            )
        ).mappings().first()
        if existing:
            return {"refund_id": str(existing["id"]), "status": existing["status"], "replayed": True}

        await _maybe_fail()
        refund_id = str(uuid.uuid4())
        await db.execute(
            text("INSERT INTO refunds (id, tenant_id, ticket_id, amount, status, idem_key, provider_ref) "
                 "VALUES (:id, :t, :tid, :a, 'SUCCESS', :k, :p)"),
            {"id": refund_id, "t": tenant_id, "tid": ticket_id, "a": amount,
             "k": idem_key, "p": f"mock-{refund_id[:8]}"},
        )
        if order_no:
            await db.execute(
                text("UPDATE orders SET refunded_total = refunded_total + :a "
                     "WHERE tenant_id = :t AND order_no = :no"),
                {"a": amount, "t": tenant_id, "no": order_no},
            )
        await db.commit()
    return {"refund_id": refund_id, "status": "SUCCESS", "replayed": False}


async def list_refunds(tenant_id: str, day: str | None = None) -> list[dict]:
    try:
        day_value = date.fromisoformat(day) if day else None
    except ValueError as e:
        raise AppError(Code.INVALID_ARGUMENT, "day 必须是 YYYY-MM-DD") from e
    async with tenant_session(tenant_id) as db:
        rows = (
            await db.execute(
                text("SELECT id, ticket_id, amount, status, created_at FROM refunds "
                     "WHERE tenant_id = :t AND created_at::date = "
                     "COALESCE(CAST(:d AS date), CURRENT_DATE) ORDER BY created_at DESC LIMIT 500"),
                {"t": tenant_id, "d": day_value},
            )
        ).mappings().all()
    return [dict(r) for r in rows]


async def apply_callback(tenant_id: str, event_id: str, refund_id: str,
                         status: str, version: int) -> dict:
    if status not in {"SUCCESS", "FAILED"}:
        raise AppError(Code.INVALID_ARGUMENT, "status 必须是 SUCCESS/FAILED")
    async with tenant_session(tenant_id) as db:
        inserted = await db.execute(
            text("INSERT INTO payment_callbacks (tenant_id, event_id, refund_id, version, status) "
                 "VALUES (:t, :e, :r, :v, :s) ON CONFLICT (tenant_id, event_id) DO NOTHING RETURNING id"),
            {"t": tenant_id, "e": event_id, "r": refund_id, "v": version, "s": status},
        )
        if inserted.first() is None:
            await db.commit()
            return {"deduped": True, "event_id": event_id}

        row = (
            await db.execute(
                text("SELECT status, callback_version FROM refunds "
                     "WHERE id = :id AND tenant_id = :t FOR UPDATE"),
                {"id": refund_id, "t": tenant_id},
            )
        ).mappings().first()
        if row is None:
            await db.rollback()
            raise AppError(Code.NOT_FOUND, "退款不存在")
        if not should_apply(version, int(row["callback_version"] or 0)):
            await db.commit()
            return {"stale": True, "current_version": row["callback_version"], "incoming_version": version}

        await db.execute(
            text("UPDATE refunds SET status = :s, callback_version = :v, updated_at = now() "
                 "WHERE id = :id AND tenant_id = :t"),
            {"s": status, "v": version, "id": refund_id, "t": tenant_id},
        )
        await db.commit()
    return {"applied": True, "status": status, "version": version}
