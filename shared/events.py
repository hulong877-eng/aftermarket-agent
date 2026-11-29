"""事件枚举与 outbox 写入。"""
from __future__ import annotations

import json

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

EVENT_TYPES = {
    "ticket.created",
    "ticket.approved",
    "refund.requested",
    "refund.succeeded",
    "refund.failed",
    "notify.requested",
}


async def enqueue(
    db: AsyncSession,
    tenant_id: str,
    aggregate_id: str,
    event_type: str,
    payload: dict,
) -> None:
    if event_type not in EVENT_TYPES:
        raise ValueError(f"未知事件类型: {event_type}")
    await db.execute(
        text(
            "INSERT INTO outbox (tenant_id, aggregate_id, event_type, payload) "
            "VALUES (:t, :a, :e, CAST(:p AS jsonb))"
        ),
        {"t": tenant_id, "a": aggregate_id, "e": event_type, "p": json.dumps(payload, ensure_ascii=False)},
    )
