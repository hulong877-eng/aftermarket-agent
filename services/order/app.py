"""order：订单/物流 mock，带故障注入；业务在 service.py。"""
from __future__ import annotations

import hmac
import json
import os
import random

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from shared.auth import Principal, require_principal, require_role
from shared.config import get_settings
from shared.db import get_session
from shared.errors import AppError, Code
from shared.webhook import verify

from . import service

router = APIRouter(tags=["order"])


class ChaosIn(BaseModel):
    mode: str
    duration: int = 30


class NewOrderIn(BaseModel):
    amount: float
    status: str = "DELIVERED"


def _valid_internal(token: str) -> bool:
    return hmac.compare_digest(token, get_settings().internal_token)


def _ensure_demo() -> None:
    if os.environ.get("DEMO_MODE", "1") == "0":
        raise AppError(Code.NOT_FOUND, "接口不存在")


@router.post("/admin/orders", status_code=201)
async def create_order(
    body: NewOrderIn,
    p: Principal = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_session),
):
    _ensure_demo()
    order_no = f"T{random.randint(100000, 999999)}"
    await db.execute(
        text("INSERT INTO orders (tenant_id, order_no, user_id, status, amount) "
             "VALUES (:t, :no, :u, :s, :a)"),
        {"t": p.tenant_id, "no": order_no, "u": p.user_id, "s": body.status, "a": body.amount},
    )
    await db.commit()
    return {"order_no": order_no, "amount": body.amount, "status": body.status}


@router.get("/v1/orders/{order_no}")
async def get_order(order_no: str, p: Principal = Depends(require_principal)):
    return await service.get_order(p.tenant_id, order_no)


@router.get("/v1/shipments/{order_no}")
async def get_shipment(order_no: str, p: Principal = Depends(require_principal)):
    return await service.get_shipment(p.tenant_id, order_no)


@router.post("/admin/chaos")
async def set_chaos(body: ChaosIn, _: Principal = Depends(require_role("admin"))):
    _ensure_demo()
    return await service.set_chaos(body.mode, body.duration)


@router.get("/admin/chaos")
async def get_chaos():
    return await service.chaos_state()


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
):
    """调用方：外部 mock 支付回调；保留 internal token + HMAC，非模块间调用。"""
    if not hmac.compare_digest(x_internal_token, get_settings().internal_token):
        raise AppError(Code.UNAUTHORIZED, "内部令牌无效")
    raw = await request.body()
    if not verify(get_settings().payment_mock_secret, x_timestamp, raw, x_signature):
        raise AppError(Code.UNAUTHORIZED, "签名或时间戳无效")
    try:
        body = MockCallbackIn(**json.loads(raw))
    except (ValueError, TypeError) as e:
        raise AppError(Code.INVALID_ARGUMENT, "回调体不合法") from e
    return await service.apply_callback(x_tenant_id, body.event_id, body.refund_id,
                                        body.status, body.version)
