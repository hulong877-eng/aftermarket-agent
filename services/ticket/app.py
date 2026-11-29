"""ticket：工单状态机、审批、幂等、outbox、对账。"""
from __future__ import annotations

import hmac
import json
import uuid

import httpx
from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from shared.audit import write_business
from shared.auth import Principal, create_access_token, require_principal, require_role
from shared.circuit import CircuitOpen, order_breaker
from shared.config import get_settings
from shared.db import get_session
from shared.errors import AppError, Code
from shared.events import enqueue
from shared.idempotency import begin, finish
from shared.limits import check

router = APIRouter(tags=["ticket"])

# 允许的状态迁移：来源状态 -> 目标状态
TRANSITIONS = {
    ("PENDING", "WAIT_APPROVAL"),
    ("PENDING", "APPROVED"),
    ("PENDING", "REJECTED"),
    ("WAIT_APPROVAL", "APPROVED"),
    ("WAIT_APPROVAL", "REJECTED"),
    ("APPROVED", "EXECUTING"),
    ("APPROVED", "REFUNDED"),
    ("APPROVED", "REFUND_FAILED"),
    ("EXECUTING", "REFUNDED"),
    ("EXECUTING", "REFUND_FAILED"),
    ("REFUND_FAILED", "REFUNDED"),
    ("PENDING", "CLOSED"),
}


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


async def _service_token(tenant_id: str) -> str:
    return create_access_token("svc-ticket", tenant_id, "service")


async def _order_get(tenant_id: str, order_no: str) -> httpx.Response:
    s = get_settings()
    async with httpx.AsyncClient(timeout=3.0) as c:
        return await c.get(
            f"{s.order_url}/v1/orders/{order_no}",
            headers={"Authorization": f"Bearer {await _service_token(tenant_id)}"},
        )


async def _order_facts(tenant_id: str, order_no: str) -> dict:
    try:
        r = await order_breaker.call(
            _order_get, tenant_id, order_no,
            failure_check=lambda resp: resp.status_code >= 500,
        )
    except CircuitOpen as e:
        raise AppError(Code.UPSTREAM_UNAVAILABLE, "订单服务熔断中") from e
    if r.status_code == 404:
        raise AppError(Code.NOT_FOUND, "订单不存在")
    if r.status_code != 200:
        raise AppError(Code.UPSTREAM_UNAVAILABLE, "订单服务不可用")
    return r.json()


async def _threshold(db: AsyncSession, tenant_id: str) -> float:
    row = (
        await db.execute(
            text("SELECT approval_threshold FROM tenant_settings WHERE tenant_id = :t"),
            {"t": tenant_id},
        )
    ).first()
    return float(row[0]) if row else 200.0


async def _transition(
    db: AsyncSession,
    tenant_id: str,
    ticket_id: str,
    from_states: tuple[str, ...],
    to_state: str,
    actor: str,
    note: str = "",
) -> None:
    if not any((src, to_state) in TRANSITIONS for src in from_states):
        raise AppError(Code.INTERNAL, f"非法迁移 {from_states}->{to_state}")
    row = (
        await db.execute(
            text(
                "UPDATE tickets SET status = :to, updated_at = now() "
                "WHERE id = :id AND tenant_id = :t AND status = ANY(CAST(:from AS text[])) "
                "RETURNING id, status"
            ),
            {"to": to_state, "id": ticket_id, "t": tenant_id, "from": list(from_states)},
        )
    ).first()
    if row is None:
        raise AppError(Code.STATE_CONFLICT, "工单状态已变化，请刷新", {"ticket_id": ticket_id})
    await db.execute(
        text(
            "INSERT INTO ticket_events (ticket_id, from_state, to_state, actor, note) "
            "VALUES (:id, :f, :t, :a, :n)"
        ),
        {"id": ticket_id, "f": from_states[0], "t": to_state, "a": actor, "n": note},
    )


@router.post("/v1/tickets", status_code=201)
async def create_ticket(
    body: CreateTicketIn,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8),
    p: Principal = Depends(require_principal),
    db: AsyncSession = Depends(get_session),
):
    endpoint = "POST /v1/tickets"
    await check(db, p.tenant_id, "ticket.create", per_minute=20,
                user_id=p.user_id, per_user_per_minute=10,
                dedupe_key=idempotency_key)
    payload = body.model_dump()
    replay = await begin(db, p.tenant_id, idempotency_key, endpoint, payload)
    if replay is not None:
        await db.commit()
        replay["replayed"] = True
        return replay

    # 业务幂等：同一订单 + 同一类型只允许一张单（即使 HTTP 幂等键不同）
    biz_key = f"ticket:{p.tenant_id}:{body.order_no}:{body.type}"
    existing = (
        await db.execute(
            text(
                "SELECT id, status, amount FROM tickets "
                "WHERE tenant_id = :t AND idem_key = :k"
            ),
            {"t": p.tenant_id, "k": biz_key},
        )
    ).mappings().first()
    if existing:
        response = {
            "ticket_id": str(existing["id"]),
            "status": existing["status"],
            "amount": float(existing["amount"]),
            "threshold": await _threshold(db, p.tenant_id),
            "replayed": True,
        }
        await finish(db, p.tenant_id, idempotency_key, endpoint, response, 201, str(existing["id"]))
        await db.commit()
        return response

    facts = await _order_facts(p.tenant_id, body.order_no)
    remaining = float(facts["amount"]) - float(facts.get("refunded_total") or 0)
    if remaining <= 0:
        raise AppError(Code.STATE_CONFLICT, "该订单已无可退金额")

    threshold = await _threshold(db, p.tenant_id)
    ticket_id = str(uuid.uuid4())
    status = "APPROVED" if remaining <= threshold else "WAIT_APPROVAL"

    inserted = await db.execute(
        text(
            "INSERT INTO tickets (id, tenant_id, order_no, type, status, amount, reason, idem_key, sla_due_at) "
            "VALUES (:id, :t, :no, :ty, 'PENDING', :amt, :r, :k, now() + interval '24 hours') "
            "ON CONFLICT (tenant_id, idem_key) DO NOTHING RETURNING id"
        ),
        {
            "id": ticket_id, "t": p.tenant_id, "no": body.order_no, "ty": body.type,
            "amt": remaining, "r": body.reason, "k": biz_key,
        },
    )
    if inserted.first() is None:
        # 不同 Idempotency-Key 并发创建同一业务单：唯一约束挡住后，回查并返回已有单
        existing = (
            await db.execute(
                text(
                    "SELECT id, status, amount FROM tickets "
                    "WHERE tenant_id = :t AND idem_key = :k"
                ),
                {"t": p.tenant_id, "k": biz_key},
            )
        ).mappings().first()
        if existing is None:
            raise AppError(Code.STATE_CONFLICT, "该订单的售后单正在创建，请稍后重试")
        response = {
            "ticket_id": str(existing["id"]),
            "status": existing["status"],
            "amount": float(existing["amount"]),
            "threshold": await _threshold(db, p.tenant_id),
            "replayed": True,
        }
        await finish(db, p.tenant_id, idempotency_key, endpoint, response, 201, str(existing["id"]))
        await db.commit()
        return response
    await db.execute(
        text(
            "INSERT INTO ticket_events (ticket_id, from_state, to_state, actor, note) "
            "VALUES (:id, NULL, 'PENDING', :a, :n)"
        ),
        {"id": ticket_id, "a": p.user_id, "n": body.reason},
    )

    if status == "APPROVED":
        await _transition(db, p.tenant_id, ticket_id, ("PENDING",), "APPROVED", "system", "小额自动通过")
        if body.type in ("refund", "return"):
            await enqueue(db, p.tenant_id, ticket_id, "refund.requested",
                          {"ticket_id": ticket_id, "amount": remaining,
                           "idem_key": f"refund:{ticket_id}"})
        else:
            await enqueue(db, p.tenant_id, ticket_id, "notify.requested",
                          {"ticket_id": ticket_id, "template": f"ticket.{body.type}"})
    else:
        await _transition(db, p.tenant_id, ticket_id, ("PENDING",), "WAIT_APPROVAL", "system", "超阈值待审批")
        await db.execute(
            text(
                "INSERT INTO approvals (tenant_id, ticket_id, required_role) "
                "VALUES (:t, :id, 'supervisor')"
            ),
            {"t": p.tenant_id, "id": ticket_id},
        )
    await enqueue(db, p.tenant_id, ticket_id, "ticket.created",
                  {"ticket_id": ticket_id, "status": status, "amount": remaining})
    await write_business(db, p.tenant_id, p.user_id, "ticket.create", ticket_id,
                         {"order_no": body.order_no, "type": body.type, "amount": remaining})

    response = {
        "ticket_id": ticket_id,
        "status": status,
        "amount": remaining,
        "threshold": threshold,
        "replayed": False,
    }
    await finish(db, p.tenant_id, idempotency_key, endpoint, response, 201, ticket_id)
    await db.commit()
    return response


@router.get("/v1/tickets/{ticket_id}")
async def get_ticket(
    ticket_id: str,
    p: Principal = Depends(require_principal),
    db: AsyncSession = Depends(get_session),
):
    row = (
        await db.execute(
            text(
                "SELECT id, order_no, type, status, amount, reason, created_at, updated_at "
                "FROM tickets WHERE id = :id AND tenant_id = :t"
            ),
            {"id": ticket_id, "t": p.tenant_id},
        )
    ).mappings().first()
    if row is None:
        raise AppError(Code.NOT_FOUND, "工单不存在")
    events = (
        await db.execute(
            text(
                "SELECT from_state, to_state, actor, note, created_at "
                "FROM ticket_events WHERE ticket_id = :id ORDER BY id"
            ),
            {"id": ticket_id},
        )
    ).mappings().all()
    refunds = (
        await db.execute(
            text(
                "SELECT id, status, amount, provider_ref, created_at FROM refunds "
                "WHERE tenant_id = :t AND ticket_id = :id ORDER BY created_at"
            ),
            {"t": p.tenant_id, "id": ticket_id},
        )
    ).mappings().all()
    return {**dict(row), "timeline": [dict(e) for e in events],
            "refunds": [dict(r) for r in refunds]}


@router.get("/v1/tickets")
async def list_tickets(
    status: str | None = Query(default=None),
    order_no: str | None = Query(default=None),
    limit: int = Query(default=20, le=100),
    p: Principal = Depends(require_principal),
    db: AsyncSession = Depends(get_session),
):
    rows = (
        await db.execute(
            text(
                "SELECT id, order_no, type, status, amount, created_at FROM tickets "
                "WHERE tenant_id = :t AND (CAST(:s AS text) IS NULL OR status = CAST(:s AS text)) "
                "AND (CAST(:no AS text) IS NULL OR order_no = CAST(:no AS text)) "
                "ORDER BY created_at DESC LIMIT :l"
            ),
            {"t": p.tenant_id, "s": status, "no": order_no, "l": limit},
        )
    ).mappings().all()
    return {"items": [dict(r) for r in rows]}


@router.post("/v1/tickets/{ticket_id}/approve")
async def approve_ticket(
    ticket_id: str,
    body: ApproveIn,
    p: Principal = Depends(require_role("supervisor", "admin")),
    db: AsyncSession = Depends(get_session),
):
    target = "APPROVED" if body.decision == "approve" else "REJECTED"
    await _transition(db, p.tenant_id, ticket_id, ("WAIT_APPROVAL",), target, p.user_id, body.note)
    await db.execute(
        text(
            "UPDATE approvals SET status = :s, approver = :u, note = :n, decided_at = now() "
            "WHERE ticket_id = :id AND status = 'PENDING' AND tenant_id = :t"
        ),
        {"s": target, "u": p.user_id, "n": body.note, "id": ticket_id, "t": p.tenant_id},
    )
    if target == "APPROVED":
        info = (
            await db.execute(
                text("SELECT amount, type FROM tickets WHERE id = :id AND tenant_id = :t"),
                {"id": ticket_id, "t": p.tenant_id},
            )
        ).first()
        if info and info[1] in ("refund", "return"):
            await enqueue(db, p.tenant_id, ticket_id, "refund.requested",
                          {"ticket_id": ticket_id, "amount": float(info[0]),
                           "idem_key": f"refund:{ticket_id}"})
        else:
            await enqueue(db, p.tenant_id, ticket_id, "notify.requested",
                          {"ticket_id": ticket_id, "template": "ticket.approved"})
    await enqueue(db, p.tenant_id, ticket_id, "ticket.approved",
                  {"ticket_id": ticket_id, "decision": body.decision})
    await write_business(db, p.tenant_id, p.user_id, "ticket.approve", ticket_id,
                         {"decision": body.decision, "note": body.note})
    await db.commit()
    return {"ticket_id": ticket_id, "status": target}


@router.post("/internal/tickets/{ticket_id}/refund-result")
async def refund_result(
    ticket_id: str,
    body: RefundResultIn,
    x_internal_token: str = Header(alias="X-Internal-Token"),
    x_tenant_id: str = Header(alias="X-Tenant-Id"),
    db: AsyncSession = Depends(get_session),
):
    if not hmac.compare_digest(x_internal_token, get_settings().internal_token):
        raise AppError(Code.UNAUTHORIZED, "内部令牌无效")
    target = "REFUNDED" if body.status == "SUCCESS" else "REFUND_FAILED"
    await _transition(db, x_tenant_id, ticket_id, ("APPROVED", "EXECUTING", "REFUND_FAILED"),
                      target, "worker", body.error or "")
    await enqueue(db, x_tenant_id, ticket_id,
                  "refund.succeeded" if target == "REFUNDED" else "refund.failed",
                  {"ticket_id": ticket_id, "refund_id": body.refund_id, "error": body.error})
    await enqueue(db, x_tenant_id, ticket_id, "notify.requested",
                  {"ticket_id": ticket_id, "template": f"refund.{body.status.lower()}"})
    await write_business(db, x_tenant_id, "worker", "ticket.refund_result", ticket_id,
                         {"status": body.status, "refund_id": body.refund_id, "error": body.error})
    await db.commit()
    return {"ticket_id": ticket_id, "status": target}


@router.post("/internal/reconcile")
async def reconcile(
    day: str | None = Query(default=None),
    x_internal_token: str = Header(alias="X-Internal-Token"),
    x_tenant_id: str = Header(alias="X-Tenant-Id"),
    db: AsyncSession = Depends(get_session),
):
    """对账：order 的退款记录 vs ticket 状态；只自动修复“退款成功但工单未回写”。"""
    if not hmac.compare_digest(x_internal_token, get_settings().internal_token):
        raise AppError(Code.UNAUTHORIZED, "内部令牌无效")
    s = get_settings()
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.get(
            f"{s.order_url}/internal/refunds",
            params={"day": day} if day else None,
            headers={"X-Internal-Token": s.internal_token, "X-Tenant-Id": x_tenant_id},
        )
    refunds = r.json().get("items", []) if r.status_code == 200 else []
    rows = (
        await db.execute(
            text(
                "SELECT id, status, amount, type FROM tickets "
                "WHERE tenant_id = :t "
                "AND created_at::date = COALESCE(CAST(:d AS date), CURRENT_DATE)"
            ),
            {"t": x_tenant_id, "d": day},
        )
    ).mappings().all()
    tickets = {str(x["id"]): x for x in rows}
    refund_by_ticket = {str(x["ticket_id"]): x for x in refunds}

    issues: list[tuple[str, str, str, dict]] = []
    for tid, rf in refund_by_ticket.items():
        t = tickets.get(tid)
        if t is None:
            continue
        if t["status"] != "REFUNDED":
            try:
                await _transition(db, x_tenant_id, tid,
                                  ("APPROVED", "EXECUTING", "REFUND_FAILED"),
                                  "REFUNDED", "reconciler", "对账自动回写")
                issues.append(("missing_ticket_writeback", tid, "AUTO_FIXED",
                               {"amount": float(rf["amount"])}))
            except AppError:
                issues.append(("missing_ticket_writeback", tid, "OPEN",
                               {"status": t["status"]}))
        elif abs(float(t["amount"]) - float(rf["amount"])) > 0.01:
            issues.append(("amount_mismatch", tid, "OPEN",
                           {"ticket": float(t["amount"]), "refund": float(rf["amount"])}))
    for tid, t in tickets.items():
        # 只有“应退款”的类型才要求存在退款记录；历史 exchange 工单可能带退款，不在此告警
        if t["type"] in ("refund", "return") and t["status"] == "REFUNDED" \
                and tid not in refund_by_ticket:
            issues.append(("missing_refund", tid, "OPEN", {}))

    for itype, ref, status, detail in issues:
        await db.execute(
            text(
                "INSERT INTO reconciliation_issues (tenant_id, type, ref, detail, status) "
                "VALUES (:t, :ty, :r, CAST(:d AS jsonb), :s)"
            ),
            {"t": x_tenant_id, "ty": itype, "r": ref,
             "d": json.dumps(detail, ensure_ascii=False), "s": status},
        )
    await db.commit()
    return {"refunds": len(refunds), "issues": len(issues),
            "items": [{"type": a, "ref": b, "status": c} for a, b, c, _ in issues]}


@router.post("/v1/tickets/reconcile")
async def reconcile_admin(
    p: Principal = Depends(require_role("admin", "supervisor")),
):
    """管理员触发对账：内部转调 /internal/reconcile（带内部令牌）。"""
    s = get_settings()
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(
            f"{s.ticket_url}/internal/reconcile",
            headers={"X-Internal-Token": s.internal_token, "X-Tenant-Id": p.tenant_id},
        )
    if r.status_code >= 400:
        raise AppError(Code.UPSTREAM_UNAVAILABLE, f"对账失败 {r.status_code}")
    return r.json()
