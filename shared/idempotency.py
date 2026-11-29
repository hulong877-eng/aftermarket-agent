"""HTTP 幂等：同键同参复用，同键异参 409。"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .errors import AppError, Code


def fingerprint(payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


async def begin(db: AsyncSession, tenant_id: str, key: str, endpoint: str, payload: dict) -> dict | None:
    """返回已存在的响应（重放）或 None（首次，继续执行）。"""
    fh = fingerprint(payload)
    inserted = (
        await db.execute(
            text(
                "INSERT INTO idempotency_keys (tenant_id, key, endpoint, request_hash) "
                "VALUES (:t, :k, :e, :h) ON CONFLICT DO NOTHING RETURNING 1"
            ),
            {"t": tenant_id, "k": key, "e": endpoint, "h": fh},
        )
    ).first()

    row = (
        await db.execute(
            text(
                "SELECT request_hash, response, status_code FROM idempotency_keys "
                "WHERE tenant_id = :t AND key = :k AND endpoint = :e"
            ),
            {"t": tenant_id, "k": key, "e": endpoint},
        )
    ).mappings().first()
    if row is None:
        raise AppError(Code.INTERNAL, "幂等记录写入失败")
    if row["request_hash"] != fh:
        raise AppError(Code.IDEMPOTENCY_CONFLICT, "同一幂等键对应了不同请求", {"key": key})
    if inserted is None and row["response"] is not None:
        return dict(row["response"])
    return None


async def finish(
    db: AsyncSession,
    tenant_id: str,
    key: str,
    endpoint: str,
    response: dict,
    status_code: int,
    resource_id: str | None = None,
) -> None:
    await db.execute(
        text(
            "UPDATE idempotency_keys SET response = CAST(:r AS jsonb), status_code = :s, "
            "resource_id = :rid WHERE tenant_id = :t AND key = :k AND endpoint = :e"
        ),
        {
            "r": json.dumps(response, ensure_ascii=False),
            "s": status_code,
            "rid": resource_id,
            "t": tenant_id,
            "k": key,
            "e": endpoint,
        },
    )
