"""会话与消息存储（含转人工状态）。"""
from __future__ import annotations

import uuid

from sqlalchemy import text

from shared.db import tenant_session


async def create_conversation(tenant_id: str, user_id: str, title: str = "") -> str:
    cid = str(uuid.uuid4())
    async with tenant_session(tenant_id) as db:
        await db.execute(
            text(
                "INSERT INTO conversations (id, tenant_id, user_id, title) "
                "VALUES (:id, :t, :u, :title)"
            ),
            {"id": cid, "t": tenant_id, "u": user_id, "title": title[:60]},
        )
        await db.commit()
    return cid


async def get_conversation(conversation_id: str, tenant_id: str) -> dict | None:
    async with tenant_session(tenant_id) as db:
        row = (
            await db.execute(
                text(
                    "SELECT id, tenant_id, user_id, status, mode, assigned_to, handoff_at "
                    "FROM conversations WHERE id = :id AND tenant_id = :t"
                ),
                {"id": conversation_id, "t": tenant_id},
            )
        ).mappings().first()
    return dict(row) if row else None


async def add_message(tenant_id: str, conversation_id: str, role: str, content: str,
                      sender_type: str, trace_id: str = "") -> dict:
    async with tenant_session(tenant_id) as db:
        row = (
            await db.execute(
                text(
                    "INSERT INTO messages (conversation_id, role, content, sender_type, trace_id) "
                    "VALUES (:c, :r, :content, :s, :tr) RETURNING id, message_id, created_at"
                ),
                {"c": conversation_id, "r": role, "content": content, "s": sender_type, "tr": trace_id},
            )
        ).mappings().first()
        await db.commit()
    return {"seq": row["id"], "message_id": str(row["message_id"]), "created_at": str(row["created_at"])}


async def list_messages(tenant_id: str, conversation_id: str, after: int = 0,
                        limit: int = 100) -> list[dict]:
    async with tenant_session(tenant_id) as db:
        rows = (
            await db.execute(
                text(
                    "SELECT id, role, content, sender_type, created_at FROM messages "
                    "WHERE conversation_id = :c AND id > :after ORDER BY id LIMIT :l"
                ),
                {"c": conversation_id, "after": after, "l": limit},
            )
        ).mappings().all()
    return [dict(r) for r in rows]


async def set_mode(conversation_id: str, tenant_id: str, mode: str,
                   agent_id: str | None = None) -> None:
    async with tenant_session(tenant_id) as db:
        await db.execute(
            text(
                "UPDATE conversations SET mode = :m, "
                "assigned_to = COALESCE(:a, assigned_to), "
                "handoff_at = CASE WHEN :m = 'human' THEN now() ELSE handoff_at END "
                "WHERE id = :id AND tenant_id = :t"
            ),
            {"m": mode, "a": agent_id, "id": conversation_id, "t": tenant_id},
        )
        await db.commit()


async def handoff_queue(tenant_id: str, limit: int = 50) -> list[dict]:
    async with tenant_session(tenant_id) as db:
        rows = (
            await db.execute(
                text(
                    "SELECT c.id, c.title, c.handoff_at, c.assigned_to, "
                    "(SELECT count(1) FROM messages m WHERE m.conversation_id = c.id) AS msg_count "
                    "FROM conversations c "
                    "WHERE c.tenant_id = :t AND c.mode = 'human' "
                    "ORDER BY c.handoff_at DESC NULLS LAST LIMIT :l"
                ),
                {"t": tenant_id, "l": limit},
            )
        ).mappings().all()
    return [dict(r) for r in rows]
