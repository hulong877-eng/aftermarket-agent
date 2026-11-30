"""RLS 引擎级验证：rw 连接不带 WHERE，只能看到当前租户；owner 能看到全部。

需要 DATABASE_RW_URL（app_rw）；反向实验把它指回 owner 时，第一个测试必须失败。
"""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text

from shared.db import engine, rw_engine, system_session, tenant_session

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not os.environ.get("E2E_BASE"), reason="需要 E2E_BASE，且栈已启动"),
]

PREFIX = "RLSENGINE"


async def test_rw_engine_sees_only_current_tenant():
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    a_ids = [str(uuid.uuid4()) for _ in range(2)]
    b_id = str(uuid.uuid4())
    try:
        async with system_session() as db:
            for tid, name in ((a, "rls-engine-a"), (b, "rls-engine-b")):
                await db.execute(text("INSERT INTO tenants (id, name, plan) VALUES (:id, :n, 'basic')"),
                                 {"id": tid, "n": f"{name}-{uuid.uuid4().hex[:8]}"})
            for i, ticket_id in enumerate(a_ids):
                await db.execute(
                    text("INSERT INTO tickets (id, tenant_id, order_no, type, status, amount, reason, idem_key) "
                         "VALUES (:id, :t, :no, 'refund', 'PENDING', 1.00, 'rls engine', :k)"),
                    {"id": ticket_id, "t": a, "no": f"{PREFIX}-A-{i}", "k": f"{PREFIX}-A-{i}"},
                )
            await db.execute(
                text("INSERT INTO tickets (id, tenant_id, order_no, type, status, amount, reason, idem_key) "
                     "VALUES (:id, :t, :no, 'refund', 'PENDING', 1.00, 'rls engine', :k)"),
                {"id": b_id, "t": b, "no": f"{PREFIX}-B", "k": f"{PREFIX}-B"},
            )
            await db.commit()

        async with tenant_session(a) as db:
            total = await db.scalar(text("SELECT count(*) FROM tickets"))
        assert total == len(a_ids), f"租户 A 看到了 {total} 行，应为 {len(a_ids)}"

        async with system_session() as db:
            total_all = await db.scalar(
                text("SELECT count(*) FROM tickets WHERE order_no LIKE :p"), {"p": f"{PREFIX}%"})
        assert total_all == len(a_ids) + 1
    finally:
        async with system_session() as db:
            await db.execute(text("DELETE FROM tickets WHERE order_no LIKE :p"), {"p": f"{PREFIX}%"})
            await db.execute(text("DELETE FROM tenants WHERE id IN (:a, :b)"), {"a": a, "b": b})
            await db.commit()
        await engine().dispose()
        await rw_engine().dispose()
        await engine().dispose()
        await rw_engine().dispose()


async def test_owner_engine_sees_all():
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    try:
        async with system_session() as db:
            for tid in (a, b):
                await db.execute(text("INSERT INTO tenants (id, name, plan) VALUES (:id, :n, 'basic')"),
                                 {"id": tid, "n": f"rls-owner-{uuid.uuid4().hex[:8]}"})
            for i, ticket_id in enumerate(ids):
                await db.execute(
                    text("INSERT INTO tickets (id, tenant_id, order_no, type, status, amount, reason, idem_key) "
                         "VALUES (:id, :t, :no, 'refund', 'PENDING', 1.00, 'rls owner', :k)"),
                    {"id": ticket_id, "t": a if i == 0 else b,
                     "no": f"{PREFIX}-OWNER-{i}", "k": f"{PREFIX}-OWNER-{i}"},
                )
            await db.commit()
        async with system_session() as db:
            total = await db.scalar(
                text("SELECT count(*) FROM tickets WHERE order_no LIKE :p"), {"p": f"{PREFIX}%"})
        assert total == 2
    finally:
        async with system_session() as db:
            await db.execute(text("DELETE FROM tickets WHERE order_no LIKE :p"), {"p": f"{PREFIX}%"})
            await db.execute(text("DELETE FROM tenants WHERE id IN (:a, :b)"), {"a": a, "b": b})
            await db.commit()
        await engine().dispose()
        await rw_engine().dispose()
