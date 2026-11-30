"""ticket：薄路由；状态机/幂等/outbox 在 service.py。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field

from shared.auth import Principal, require_principal, require_role

from . import service
from .service import TRANSITIONS as TRANSITIONS

router = APIRouter(tags=["ticket"])


class CreateTicketIn(BaseModel):
    order_no: str = Field(min_length=2, max_length=64)
    type: str = Field(pattern="^(refund|return|exchange|complaint)$")
    reason: str = Field(min_length=2, max_length=200)


class ApproveIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    note: str = ""


class RefundResultIn(BaseModel):
    status: str = Field(pattern="^(SUCCESS|FAILED)$")
    refund_id: str | None = None
    error: str | None = None


@router.post("/v1/tickets", status_code=201)
async def create_ticket(
    body: CreateTicketIn,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8),
    p: Principal = Depends(require_principal),
):
    return await service.create_ticket(p.tenant_id, p.user_id, body.order_no,
                                       body.type, body.reason, idempotency_key)


@router.get("/v1/tickets/{ticket_id}")
async def get_ticket(ticket_id: str, p: Principal = Depends(require_principal)):
    return await service.get_ticket(ticket_id, p.tenant_id)


@router.get("/v1/tickets")
async def list_tickets(
    status: str | None = Query(default=None),
    order_no: str | None = Query(default=None),
    limit: int = Query(default=20, le=100),
    p: Principal = Depends(require_principal),
):
    return {"items": await service.list_tickets(p.tenant_id, status, order_no, limit)}


@router.post("/v1/tickets/{ticket_id}/approve")
async def approve_ticket(
    ticket_id: str,
    body: ApproveIn,
    p: Principal = Depends(require_role("supervisor", "admin")),
):
    return await service.approve(ticket_id, p.tenant_id, p.user_id, body.decision, body.note)


@router.post("/v1/tickets/reconcile")
async def reconcile_admin(
    p: Principal = Depends(require_role("admin", "supervisor")),
):
    return await service.reconcile(p.tenant_id)
