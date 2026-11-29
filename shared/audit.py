"""审计写入：认证审计 + 业务审计（哈希链）。"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def write_auth(db: AsyncSession, tenant_id: str | None, user_id: str | None,
                     action: str, ip: str = "", ua: str = "", trace_id: str = "") -> None:
    await db.execute(
        text(
            "INSERT INTO auth_audit (tenant_id, user_id, action, ip, user_agent, trace_id) "
            "VALUES (:t, :u, :a, :ip, :ua, :tr)"
        ),
        {"t": tenant_id, "u": user_id, "a": action, "ip": ip, "ua": ua, "tr": trace_id},
    )


async def write_business(db: AsyncSession, tenant_id: str, actor: str, action: str,
                         target: str = "", payload: dict | None = None,
                         trace_id: str = "") -> None:
    last = (
        await db.execute(
            text("SELECT hash FROM business_audit WHERE tenant_id = :t ORDER BY id DESC LIMIT 1"),
            {"t": tenant_id},
        )
    ).scalar()
    prev = last or ""
    body = json.dumps(payload or {}, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(f"{prev}|{tenant_id}|{actor}|{action}|{target}|{body}".encode()).hexdigest()
    await db.execute(
        text(
            "INSERT INTO business_audit "
            "(tenant_id, actor, action, target, payload, trace_id, prev_hash, hash) "
            "VALUES (:t, :a, :ac, :tg, CAST(:p AS jsonb), :tr, :prev, :h)"
        ),
        {"t": tenant_id, "a": actor, "ac": action, "tg": target, "p": body,
         "tr": trace_id, "prev": prev, "h": digest},
    )
