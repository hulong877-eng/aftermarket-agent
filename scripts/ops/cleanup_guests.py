"""清理 24 小时前的游客租户，避免演示库无限膨胀。

用法：
    python -m scripts.ops.cleanup_guests            # 只统计
    python -m scripts.ops.cleanup_guests --apply    # 实际删除
Chroma 向量按 tenant 过滤，租户删除后不可见，但不会立即回收；需要时可重建集合。
"""
from __future__ import annotations

import asyncio
import sys

from sqlalchemy import text

from shared.db import system_session

SQLS = [
    "DELETE FROM chat_jobs WHERE tenant_id = :t",
    "DELETE FROM messages WHERE conversation_id IN (SELECT id FROM conversations WHERE tenant_id = :t)",
    "DELETE FROM conversation_states WHERE tenant_id = :t",
    "DELETE FROM conversations WHERE tenant_id = :t",
    "DELETE FROM ticket_events WHERE ticket_id IN (SELECT id FROM tickets WHERE tenant_id = :t)",
    "DELETE FROM approvals WHERE tenant_id = :t",
    "DELETE FROM refunds WHERE tenant_id = :t",
    "DELETE FROM tickets WHERE tenant_id = :t",
    "DELETE FROM notifications WHERE tenant_id = :t",
    "DELETE FROM shipments WHERE tenant_id = :t",
    "DELETE FROM orders WHERE tenant_id = :t",
    "DELETE FROM chunks WHERE tenant_id = :t",
    "DELETE FROM documents WHERE tenant_id = :t",
    "DELETE FROM idempotency_keys WHERE tenant_id = :t",
    "DELETE FROM outbox WHERE tenant_id = :t",
    "DELETE FROM reconciliation_issues WHERE tenant_id = :t",
    "DELETE FROM auth_audit WHERE tenant_id = :t",
    "DELETE FROM business_audit WHERE tenant_id = :t",
    "DELETE FROM user_credentials WHERE user_id IN (SELECT id FROM users WHERE tenant_id = :t)",
    "DELETE FROM users WHERE tenant_id = :t",
    "DELETE FROM tenant_settings WHERE tenant_id = :t",
    "DELETE FROM tenants WHERE id = :t",
]


async def main(apply: bool) -> int:
    async with system_session() as db:
        rows = (await db.execute(text(
            "SELECT id, name, created_at FROM tenants "
            "WHERE name LIKE 'guest-%' AND created_at < now() - interval '24 hours' "
            "ORDER BY created_at"
        ))).mappings().all()
        print(f"待清理 guest 租户：{len(rows)}")
        for r in rows[:20]:
            print(" ", r["name"], r["created_at"])
        if not rows:
            return 0
        if not apply:
            print("只统计，不删除；加 --apply 执行")
            return 0
        for r in rows:
            for sql in SQLS:
                await db.execute(text(sql), {"t": str(r["id"])})
        await db.commit()
        print(f"已删除 {len(rows)} 个 guest 租户")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main("--apply" in sys.argv)))
