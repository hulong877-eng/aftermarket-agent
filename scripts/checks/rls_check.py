"""RLS 探针：只验证策略存在与 app_rw 权限，不验证 HTTP 运行时路径。

真正的运行时验证见 tests/integration/test_rls_runtime.py。

用法：
    docker compose --project-directory . -f deploy/compose.yml \
      exec -T app python -m scripts.checks.rls_check
需要先执行 alembic upgrade head（0007 + 0010 + 0015）。
"""
from __future__ import annotations

import asyncio
import sys
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from shared.config import get_settings
from shared.db import engine

DEMO_TENANT = "SELECT id::text FROM tenants WHERE name = 'demo-shop' LIMIT 1"


async def main() -> int:
    ok = True

    def check(name: str, cond: bool, extra: str = "") -> None:
        nonlocal ok
        print(("PASS  " if cond else "FAIL  ") + name + (f"  {extra}" if extra else ""))
        ok = ok and cond

    b_tenant = str(uuid.uuid4())
    b_ticket = str(uuid.uuid4())
    b_order = str(uuid.uuid4())

    async with engine().connect() as conn:
        a_tenant = await conn.scalar(text(DEMO_TENANT))
        if not a_tenant:
            print("FAIL  找不到 demo-shop，先执行 seed")
            return 1
        await conn.execute(text("INSERT INTO tenants (id, name) VALUES (:i, 'rls-probe')"), {"i": b_tenant})
        await conn.execute(text(
            "INSERT INTO tickets (id, tenant_id, order_no, type, status, amount, reason, idem_key) "
            "VALUES (:i, :t, 'B1001', 'refund', 'PENDING', 1.00, 'rls', 'rls-probe')"
        ), {"i": b_ticket, "t": b_tenant})
        await conn.execute(text(
            "INSERT INTO orders (id, tenant_id, order_no, status, amount) "
            "VALUES (:i, :t, 'B1001', 'PAID', 1.00)"
        ), {"i": b_order, "t": b_tenant})
        await conn.execute(text(
            "INSERT INTO refunds (tenant_id, ticket_id, amount, status, idem_key) "
            "VALUES (:t, :tid, 1.00, 'SUCCESS', 'rls-refund')"
        ), {"t": b_tenant, "tid": b_ticket})
        await conn.commit()

    # 与运行时一致：以 app_rw 登录，而不是 SET ROLE
    rw_url = get_settings().database_url.replace("://app:", "://app_rw:")
    rw = create_async_engine(rw_url, pool_size=1)

    try:
        async with rw.connect() as conn:
            await conn.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": a_tenant})
            for table in ("tickets", "orders", "refunds"):
                rows = await conn.scalar(text(
                    f"SELECT count(*) FROM {table} WHERE tenant_id = :t"
                ), {"t": b_tenant})
                check(f"租户 A 看不到 B 的 {table}", rows == 0, f"count={rows}")

            await conn.execute(text("SELECT set_config('app.tenant_id', '', false)"))
            for table in ("tickets", "orders", "refunds"):
                got = await conn.scalar(text(f"SELECT count(*) FROM {table}"))
                check(f"未设置租户时 {table} 返回 0 行", got == 0, f"count={got}")

            await conn.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": a_tenant})
            try:
                await conn.execute(text(
                    "INSERT INTO tickets (id, tenant_id, order_no, type, status, amount, reason, idem_key) "
                    "VALUES (:i, :t, 'B1002', 'refund', 'PENDING', 1.00, 'cross', 'rls-cross')"
                ), {"i": str(uuid.uuid4()), "t": b_tenant})
                await conn.rollback()
                check("跨租户写入被拒绝", False, "居然成功")
            except Exception as e:  # noqa: BLE001
                await conn.rollback()
                check("跨租户写入被拒绝", "row-level security" in str(e).lower(), str(e)[:80])

            # 最小权限：mono 的 auth 需要 users，但系统内部表仍应对 app_rw 关闭
            try:
                await conn.execute(text("SELECT count(*) FROM notifications"))
                check("app_rw 不能读 notifications", False, "居然能读")
            except Exception as e:  # noqa: BLE001
                await conn.rollback()
                check("app_rw 不能读 notifications", "permission denied" in str(e).lower(), str(e)[:80])
    finally:
        await rw.dispose()
        async with engine().connect() as conn:
            await conn.execute(text("DELETE FROM refunds WHERE tenant_id = :t"), {"t": b_tenant})
            await conn.execute(text("DELETE FROM orders WHERE id = :i"), {"i": b_order})
            await conn.execute(text("DELETE FROM tickets WHERE id = :i"), {"i": b_ticket})
            await conn.execute(text("DELETE FROM tenants WHERE id = :i"), {"i": b_tenant})
            await conn.commit()

    print("\nRLS CHECK", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
