"""ticket 业务层：状态机、幂等、outbox、审批、对账。"""
from __future__ import annotations

import json
import uuid

from sqlalchemy import text

from services.order import service as order_service
from shared.audit import write_business
from shared.db import tenant_session
from shared.errors import AppError, Code
from shared.events import enqueue
from shared.idempotency import begin, finish
from shared.limits import check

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


async def _threshold(db, tenant_id: str) -> float:
    row = (
        await db.execute(text("SELECT approval_threshold FROM tenant_settings WHERE tenant_id = :t"),
                         {"t": tenant_id})
    ).first()
    return float(row[0]) if row else 200.0


async def _transition(db, tenant_id: str, ticket_id: str, from_states: tuple[str, ...],
                      to_state: str, actor: str, note: str = "") -> None:
    if not any((src, to_state) in TRANSITIONS for src in from_states):
        raise AppError(Code.INTERNAL, f"非法迁移 {from_states}->{to_state}")
    row = (
        await db.execute(
            text("UPDATE tickets SET status = :to, updated_at = now() "
                 "WHERE id = :id AND tenant_id = :t AND status = ANY(CAST(:from AS text[])) "
                 "RETURNING id, status"),
            {"to": to_state, "id": ticket_id, "t": tenant_id, "from": list(from_states)},
        )
    ).first()
    if row is None:
        raise AppError(Code.STATE_CONFLICT, "工单状态已变化，请刷新", {"ticket_id": ticket_id})
    await db.execute(
        text("INSERT INTO ticket_events (ticket_id, from_state, to_state, actor, note) "
             "VALUES (:id, :f, :t, :a, :n)"),
        {"id": ticket_id, "f": from_states[0], "t": to_state, "a": actor, "n": note},
    )


async def create_ticket(tenant_id: str, user_id: str, order_no: str, type_: str,
                        reason: str, idem_key: str) -> dict:
    endpoint = "POST /v1/tickets"
    async with tenant_session(tenant_id) as db:
        await check(db, tenant_id, "ticket.create", per_minute=20,
                    user_id=user_id, per_user_per_minute=10, dedupe_key=idem_key)
        payload = {"order_no": order_no, "type": type_, "reason": reason}
        replay = await begin(db, tenant_id, idem_key, endpoint, payload)
        if replay is not None:
            await db.commit()
            replay["replayed"] = True
            return replay

        biz_key = f"ticket:{tenant_id}:{order_no}:{type_}"
        existing = (
            await db.execute(
                text("SELECT id, status, amount FROM tickets WHERE tenant_id = :t AND idem_key = :k"),
                {"t": tenant_id, "k": biz_key},
            )
        ).mappings().first()
        if existing:
            response = {
                "ticket_id": str(existing["id"]), "status": existing["status"],
                "amount": float(existing["amount"]),
                "threshold": await _threshold(db, tenant_id), "replayed": True,
            }
            await finish(db, tenant_id, idem_key, endpoint, response, 201, str(existing["id"]))
            await db.commit()
            return response

        facts = await order_service.get_order(tenant_id, order_no)
        remaining = float(facts["amount"]) - float(facts.get("refunded_total") or 0)
        if remaining <= 0:
            raise AppError(Code.STATE_CONFLICT, "该订单已无可退金额")

        threshold = await _threshold(db, tenant_id)
        ticket_id = str(uuid.uuid4())
        status = "APPROVED" if remaining <= threshold else "WAIT_APPROVAL"
        inserted = await db.execute(
            text("INSERT INTO tickets (id, tenant_id, order_no, type, status, amount, reason, idem_key, sla_due_at) "
                 "VALUES (:id, :t, :no, :ty, 'PENDING', :amt, :r, :k, now() + interval '24 hours') "
                 "ON CONFLICT (tenant_id, idem_key) DO NOTHING RETURNING id"),
            {"id": ticket_id, "t": tenant_id, "no": order_no, "ty": type_,
             "amt": remaining, "r": reason, "k": biz_key},
        )
        if inserted.first() is None:
            existing = (
                await db.execute(
                    text("SELECT id, status, amount FROM tickets WHERE tenant_id = :t AND idem_key = :k"),
                    {"t": tenant_id, "k": biz_key},
                )
            ).mappings().first()
            if existing is None:
                raise AppError(Code.STATE_CONFLICT, "该订单的售后单正在创建，请稍后重试")
            response = {
                "ticket_id": str(existing["id"]), "status": existing["status"],
                "amount": float(existing["amount"]),
                "threshold": await _threshold(db, tenant_id), "replayed": True,
            }
            await finish(db, tenant_id, idem_key, endpoint, response, 201, str(existing["id"]))
            await db.commit()
            return response

        await db.execute(
            text("INSERT INTO ticket_events (ticket_id, from_state, to_state, actor, note) "
                 "VALUES (:id, NULL, 'PENDING', :a, :n)"),
            {"id": ticket_id, "a": user_id, "n": reason},
        )
        if status == "APPROVED":
            await _transition(db, tenant_id, ticket_id, ("PENDING",), "APPROVED", "system", "小额自动通过")
            if type_ in ("refund", "return"):
                await enqueue(db, tenant_id, ticket_id, "refund.requested",
                              {"ticket_id": ticket_id, "amount": remaining,
                               "idem_key": f"refund:{ticket_id}"})
            else:
                await enqueue(db, tenant_id, ticket_id, "notify.requested",
                              {"ticket_id": ticket_id, "template": f"ticket.{type_}"})
        else:
            await _transition(db, tenant_id, ticket_id, ("PENDING",), "WAIT_APPROVAL",
                              "system", "超阈值待审批")
            await db.execute(
                text("INSERT INTO approvals (tenant_id, ticket_id, required_role) "
                     "VALUES (:t, :id, 'supervisor')"), {"t": tenant_id, "id": ticket_id})
        await enqueue(db, tenant_id, ticket_id, "ticket.created",
                      {"ticket_id": ticket_id, "status": status, "amount": remaining})
        await write_business(db, tenant_id, user_id, "ticket.create", ticket_id,
                             {"order_no": order_no, "type": type_, "amount": remaining})
        response = {"ticket_id": ticket_id, "status": status, "amount": remaining,
                    "threshold": threshold, "replayed": False}
        await finish(db, tenant_id, idem_key, endpoint, response, 201, ticket_id)
        await db.commit()
    return response


async def approve(ticket_id: str, tenant_id: str, approver_id: str,
                  decision: str, note: str) -> dict:
    target = "APPROVED" if decision == "approve" else "REJECTED"
    async with tenant_session(tenant_id) as db:
        await _transition(db, tenant_id, ticket_id, ("WAIT_APPROVAL",), target, approver_id, note)
        await db.execute(
            text("UPDATE approvals SET status = :s, approver = :u, note = :n, decided_at = now() "
                 "WHERE ticket_id = :id AND status = 'PENDING' AND tenant_id = :t"),
            {"s": target, "u": approver_id, "n": note, "id": ticket_id, "t": tenant_id},
        )
        if target == "APPROVED":
            info = (
                await db.execute(text("SELECT amount, type FROM tickets WHERE id = :id AND tenant_id = :t"),
                                 {"id": ticket_id, "t": tenant_id})
            ).first()
            if info and info[1] in ("refund", "return"):
                await enqueue(db, tenant_id, ticket_id, "refund.requested",
                              {"ticket_id": ticket_id, "amount": float(info[0]),
                               "idem_key": f"refund:{ticket_id}"})
            else:
                await enqueue(db, tenant_id, ticket_id, "notify.requested",
                              {"ticket_id": ticket_id, "template": "ticket.approved"})
        await enqueue(db, tenant_id, ticket_id, "ticket.approved",
                      {"ticket_id": ticket_id, "decision": decision})
        await write_business(db, tenant_id, approver_id, "ticket.approve", ticket_id,
                             {"decision": decision, "note": note})
        await db.commit()
    return {"ticket_id": ticket_id, "status": target}


async def apply_refund_result(ticket_id: str, tenant_id: str, status: str,
                              refund_id: str | None, error: str | None) -> None:
    target = "REFUNDED" if status == "SUCCESS" else "REFUND_FAILED"
    async with tenant_session(tenant_id) as db:
        await _transition(db, tenant_id, ticket_id, ("APPROVED", "EXECUTING", "REFUND_FAILED"),
                          target, "worker", error or "")
        await enqueue(db, tenant_id, ticket_id,
                      "refund.succeeded" if target == "REFUNDED" else "refund.failed",
                      {"ticket_id": ticket_id, "refund_id": refund_id, "error": error})
        await enqueue(db, tenant_id, ticket_id, "notify.requested",
                      {"ticket_id": ticket_id, "template": f"refund.{status.lower()}"})
        await write_business(db, tenant_id, "worker", "ticket.refund_result", ticket_id,
                             {"status": status, "refund_id": refund_id, "error": error})
        await db.commit()


async def get_ticket(ticket_id: str, tenant_id: str) -> dict:
    async with tenant_session(tenant_id) as db:
        row = (
            await db.execute(
                text("SELECT id, order_no, type, status, amount, reason, created_at, updated_at "
                     "FROM tickets WHERE id = :id AND tenant_id = :t"),
                {"id": ticket_id, "t": tenant_id},
            )
        ).mappings().first()
        if row is None:
            raise AppError(Code.NOT_FOUND, "工单不存在")
        events = (
            await db.execute(
                text("SELECT from_state, to_state, actor, note, created_at "
                     "FROM ticket_events WHERE ticket_id = :id ORDER BY id"), {"id": ticket_id})
        ).mappings().all()
        refunds = (
            await db.execute(
                text("SELECT id, status, amount, provider_ref, created_at FROM refunds "
                     "WHERE tenant_id = :t AND ticket_id = :id ORDER BY created_at"),
                {"t": tenant_id, "id": ticket_id})
        ).mappings().all()
    return {**dict(row), "timeline": [dict(e) for e in events], "refunds": [dict(r) for r in refunds]}


async def list_tickets(tenant_id: str, status: str | None = None,
                       order_no: str | None = None, limit: int = 20) -> list[dict]:
    async with tenant_session(tenant_id) as db:
        rows = (
            await db.execute(
                text("SELECT id, order_no, type, status, amount, created_at FROM tickets "
                     "WHERE tenant_id = :t AND (CAST(:s AS text) IS NULL OR status = CAST(:s AS text)) "
                     "AND (CAST(:no AS text) IS NULL OR order_no = CAST(:no AS text)) "
                     "ORDER BY created_at DESC LIMIT :l"),
                {"t": tenant_id, "s": status, "no": order_no, "l": limit},
            )
        ).mappings().all()
    return [dict(r) for r in rows]


async def reconcile(tenant_id: str, day: str | None = None) -> dict:
    refunds = await order_service.list_refunds(tenant_id, day)
    async with tenant_session(tenant_id) as db:
        rows = (
            await db.execute(
                text("SELECT id, status, amount, type FROM tickets WHERE tenant_id = :t "
                     "AND created_at::date = COALESCE(CAST(:d AS date), CURRENT_DATE)"),
                {"t": tenant_id, "d": day},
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
                    await _transition(db, tenant_id, tid, ("APPROVED", "EXECUTING", "REFUND_FAILED"),
                                      "REFUNDED", "reconciler", "对账自动回写")
                    issues.append(("missing_ticket_writeback", tid, "AUTO_FIXED",
                                   {"amount": float(rf["amount"])}))
                except AppError:
                    issues.append(("missing_ticket_writeback", tid, "OPEN", {"status": t["status"]}))
            elif abs(float(t["amount"]) - float(rf["amount"])) > 0.01:
                issues.append(("amount_mismatch", tid, "OPEN",
                               {"ticket": float(t["amount"]), "refund": float(rf["amount"])}))
        for tid, t in tickets.items():
            if t["type"] in ("refund", "return") and t["status"] == "REFUNDED" \
                    and tid not in refund_by_ticket:
                issues.append(("missing_refund", tid, "OPEN", {}))
        for itype, ref, status, detail in issues:
            await db.execute(
                text("INSERT INTO reconciliation_issues (tenant_id, type, ref, detail, status) "
                     "VALUES (:t, :ty, :r, CAST(:d AS jsonb), :s)"),
                {"t": tenant_id, "ty": itype, "r": ref,
                 "d": json.dumps(detail, ensure_ascii=False), "s": status},
            )
        await db.commit()
    return {"refunds": len(refunds), "issues": len(issues),
            "items": [{"type": a, "ref": b, "status": c} for a, b, c, _ in issues]}
