"""chat 异步任务：创建/查询 job 的 SQL。"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from shared.db import tenant_session


async def create_or_get_job(
    tenant_id: str,
    conversation_id: str,
    user_message_id: int,
    idempotency_key: str,
) -> dict:
    async with tenant_session(tenant_id) as db:
        row = (
            await db.execute(
                text(
                    "INSERT INTO chat_jobs "
                    "(tenant_id, conversation_id, user_message_id, idempotency_key) "
                    "VALUES (:t, :c, :m, :k) "
                    "ON CONFLICT (tenant_id, idempotency_key) DO UPDATE "
                    "SET updated_at = chat_jobs.updated_at "
                    "RETURNING id, status, conversation_id, result_message_id, error"
                ),
                {"t": tenant_id, "c": conversation_id, "m": user_message_id, "k": idempotency_key},
            )
        ).mappings().first()
        await db.commit()
    return dict(row) if row else {}


async def get_job(tenant_id: str, job_id: str) -> dict | None:
    async with tenant_session(tenant_id) as db:
        row = (
            await db.execute(
                text(
                    "SELECT id, conversation_id, status, attempt, error, result_message_id "
                    "FROM chat_jobs WHERE id = :id AND tenant_id = :t"
                ),
                {"id": job_id, "t": tenant_id},
            )
        ).mappings().first()
    return dict(row) if row else None


async def claim_job(db: AsyncSession) -> dict | None:
    """原子抢单：子查询 FOR UPDATE SKIP LOCKED，再按 id+status 更新。"""
    row = (
        await db.execute(
            text(
                "UPDATE chat_jobs SET status = 'RUNNING', attempt = attempt + 1, "
                "started_at = now(), updated_at = now() "
                "WHERE id = ("
                "  SELECT id FROM chat_jobs WHERE status = 'PENDING' "
                "  ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED"
                ") AND status = 'PENDING' "
                "RETURNING id, tenant_id, conversation_id, user_message_id, attempt"
            )
        )
    ).mappings().first()
    if row:
        await db.commit()
    return dict(row) if row else None
