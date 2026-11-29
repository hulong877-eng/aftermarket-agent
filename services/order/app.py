"""order：订单/物流 mock，带故障注入。"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import time
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from shared.auth import Principal, require_principal, require_role
from shared.config import get_settings
from shared.db import get_session
from shared.errors import AppError, Code
from shared.webhook import should_apply, verify

router = APIRouter(tags=["order"])

_chaos: dict[str, object] = {"mode": "off", "until": 0.0}


class ChaosIn(BaseModel):
    mode: str  # off | timeout | error | slow
    duration: int = 30


class NewOrderIn(BaseModel):
    amount: float
    status: str = "DELIVERED"


def _valid_internal(token: str) -> bool:
    return hmac.compare_digest(token, get_settings().internal_token)


def _ensure_demo() -> None:
    """演示用接口（造订单/故障注入）在 DEMO_MODE=0 时关闭。"""
    if os.environ.get("DEMO_MODE", "1") == "0":
        raise AppError(Code.NOT_FOUND, "接口不存在")


@router.post("/admin/orders", status_code=201)
async def create_order(
    body: NewOrderIn,
    p: Principal = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_session),
):
    _ensure_demo()
    import random

    order_no = f"T{random.randint(100000, 999999)}"
    await db.execute(
        text(
            "INSERT INTO orders (tenant_id, order_no, user_id, status, amount) "
            "VALUES (:t, :no, :u, :s, :a)"
        ),
        {"t": p.tenant_id, "no": order_no, "u": p.user_id, "s": body.status, "a": body.amount},
    )
    await db.commit()
    return {"order_no": order_no, "amount": body.amount, "status": body.status}


@router.get("/v1/orders/{order_no}")
async def get_order(
    order_no: str,
    p: Principal = Depends(require_principal),
    db: AsyncSession = Depends(get_session),
):
    await _maybe_fail()
    row = (
        await db.execute(
            text(
                "SELECT order_no, status, amount, refunded_total, created_at "
                "FROM orders WHERE tenant_id = :tid AND order_no = :no"
            ),
            {"tid": p.tenant_id, "no": order_no},
        )
    ).mappings().first()
    if row is None:
        raise AppError(Code.NOT_FOUND, "订单不存在")
    return dict(row)


@router.get("/v1/shipments/{order_no}")
async def get_shipment(
    order_no: str,
    p: Principal = Depends(require_principal),
    db: AsyncSession = Depends(get_session),
):
    await _maybe_fail()
    row = (
        await db.execute(
            text(
                "SELECT carrier, tracking_no, status, updated_at "
                "FROM shipments WHERE tenant_id = :tid AND order_no = :no"
            ),
            {"tid": p.tenant_id, "no": order_no},
        )
    ).mappings().first()
    if row is None:
        raise AppError(Code.NOT_FOUND, "物流信息不存在")
    return dict(row)


@router.post("/admin/chaos")
async def set_chaos(body: ChaosIn, _: Principal = Depends(require_role("admin"))):
    _ensure_demo()
    if body.mode not in {"off", "timeout", "error", "slow"}:
        raise AppError(Code.INVALID_ARGUMENT, "mode 必须是 off/timeout/error/slow")
    _chaos["mode"] = body.mode
    _chaos["until"] = time.time() + max(0, body.duration)
    return {"mode": body.mode, "duration": body.duration}


@router.get("/admin/chaos")
async def get_chaos():
    if time.time() > float(_chaos["until"]):
        return {"mode": "off"}
    return {"mode": _chaos["mode"], "until": _chaos["until"]}


async def _maybe_fail() -> None:
    if time.time() > float(_chaos["until"]):
        _chaos["mode"] = "off"
        return
    mode = _chaos["mode"]
    if mode == "timeout":
        await asyncio.sleep(10)
    elif mode == "slow":
        await asyncio.sleep(2)
    elif mode == "error":
        raise AppError(Code.UPSTREAM_UNAVAILABLE, "order 服务故障注入")


class RefundIn(BaseModel):
    ticket_id: str
    order_no: str | None = None
    amount: float
    idem_key: str


@router.post("/internal/refunds")
async def create_refund(
    body: RefundIn,
    x_internal_token: str = Header(alias="X-Internal-Token"),
    x_tenant_id: str = Header(alias="X-Tenant-Id"),
    db: AsyncSession = Depends(get_session),
):
    if not _valid_internal(x_internal_token):
        raise AppError(Code.UNAUTHORIZED, "内部令牌无效")

    existing = (
        await db.execute(
            text(
                "SELECT id, status, amount, provider_ref FROM refunds "
                "WHERE tenant_id = :t AND idem_key = :k"
            ),
            {"t": x_tenant_id, "k": body.idem_key},
        )
    ).mappings().first()
    if existing:
        return {"refund_id": str(existing["id"]), "status": existing["status"], "replayed": True}

    await _maybe_fail()

    refund_id = str(uuid.uuid4())
    await db.execute(
        text(
            "INSERT INTO refunds (id, tenant_id, ticket_id, amount, status, idem_key, provider_ref) "
            "VALUES (:id, :t, :tid, :a, 'SUCCESS', :k, :p)"
        ),
        {
            "id": refund_id, "t": x_tenant_id, "tid": body.ticket_id,
            "a": body.amount, "k": body.idem_key, "p": f"mock-{refund_id[:8]}",
        },
    )
    if body.order_no:
        await db.execute(
            text(
                "UPDATE orders SET refunded_total = refunded_total + :a "
                "WHERE tenant_id = :t AND order_no = :no"
            ),
            {"a": body.amount, "t": x_tenant_id, "no": body.order_no},
        )
    await db.commit()
    return {"refund_id": refund_id, "status": "SUCCESS", "replayed": False}


@router.get("/internal/refunds")
async def list_refunds(
    day: str | None = Query(default=None, description="YYYY-MM-DD，默认今天"),
    x_internal_token: str = Header(alias="X-Internal-Token"),
    x_tenant_id: str = Header(alias="X-Tenant-Id"),
    db: AsyncSession = Depends(get_session),
):
    if not _valid_internal(x_internal_token):
        raise AppError(Code.UNAUTHORIZED, "内部令牌无效")
    try:
        day_value = date.fromisoformat(day) if day else None
    except ValueError as e:
        raise AppError(Code.INVALID_ARGUMENT, "day 必须是 YYYY-MM-DD") from e
    rows = (
        await db.execute(
            text(
                "SELECT id, ticket_id, amount, status, created_at FROM refunds "
                "WHERE tenant_id = :t AND created_at::date = COALESCE(CAST(:d AS date), CURRENT_DATE) "
                "ORDER BY created_at DESC LIMIT 500"
            ),
            {"t": x_tenant_id, "d": day_value},
        )
    ).mappings().all()
    return {"items": [dict(r) for r in rows]}


class MockCallbackIn(BaseModel):
    event_id: str
    refund_id: str
    status: str
    version: int = 1


@router.post("/internal/payments/mock-callback")
async def mock_payment_callback(
    request: Request,
    x_signature: str | None = Header(default=None, alias="X-Signature"),
    x_timestamp: str | None = Header(default=None, alias="X-Timestamp"),
    x_internal_token: str = Header(alias="X-Internal-Token"),
    x_tenant_id: str = Header(alias="X-Tenant-Id"),
    db: AsyncSession = Depends(get_session),
):
    """mock 支付回调：HMAC 验签、5 分钟时间窗、event_id 去重、version 乱序丢弃。"""
    if not hmac.compare_digest(x_internal_token, get_settings().internal_token):
        raise AppError(Code.UNAUTHORIZED, "内部令牌无效")
    raw = await request.body()
    if not verify(get_settings().payment_mock_secret, x_timestamp, raw, x_signature):
        raise AppError(Code.UNAUTHORIZED, "签名或时间戳无效")
    try:
        body = MockCallbackIn(**json.loads(raw))
    except (ValueError, TypeError) as e:
        raise AppError(Code.INVALID_ARGUMENT, "回调体不合法") from e
    if body.status not in {"SUCCESS", "FAILED"}:
        raise AppError(Code.INVALID_ARGUMENT, "status 必须是 SUCCESS/FAILED")

    inserted = await db.execute(
        text(
            "INSERT INTO payment_callbacks (tenant_id, event_id, refund_id, version, status) "
            "VALUES (:t, :e, :r, :v, :s) "
            "ON CONFLICT (tenant_id, event_id) DO NOTHING RETURNING id"
        ),
        {"t": x_tenant_id, "e": body.event_id, "r": body.refund_id,
         "v": body.version, "s": body.status},
    )
    if inserted.first() is None:
        await db.commit()
        return {"deduped": True, "event_id": body.event_id}

    row = (
        await db.execute(
            text("SELECT status, callback_version FROM refunds "
                 "WHERE id = :id AND tenant_id = :t FOR UPDATE"),
            {"id": body.refund_id, "t": x_tenant_id},
        )
    ).mappings().first()
    if row is None:
        await db.rollback()
        raise AppError(Code.NOT_FOUND, "退款不存在")

    if not should_apply(body.version, int(row["callback_version"] or 0)):
        await db.commit()
        return {"stale": True, "current_version": row["callback_version"],
                "incoming_version": body.version}

    await db.execute(
        text("UPDATE refunds SET status = :s, callback_version = :v, updated_at = now() "
             "WHERE id = :id AND tenant_id = :t"),
        {"s": body.status, "v": body.version, "id": body.refund_id, "t": x_tenant_id},
    )
    await db.commit()
    return {"applied": True, "status": body.status, "version": body.version}
