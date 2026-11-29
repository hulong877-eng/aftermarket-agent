"""RLS 探针：与运行时一致，直接用 app_rw 登录连接，验证策略。

用法：
    docker compose --project-directory . -f deploy/compose.yml \
      exec -T gateway python -m scripts.rls_check
需要先执行 alembic upgrade head（0007）。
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
        await conn.commit()

    # 与运行时一致：以 app_rw 登录，而不是 SET ROLE
    rw_url = get_settings().database_url.replace("://app:", "://app_rw:")
    rw = create_async_engine(rw_url, pool_size=1)

    try:
        async with rw.connect() as conn:
            await conn.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": a_tenant})
            b_rows = await conn.scalar(text(
                "SELECT count(*) FROM tickets WHERE tenant_id = :t"
            ), {"t": b_tenant})
            check("租户 A 看不到 B 的工单", b_rows == 0, f"count={b_rows}")

            await conn.execute(text("SELECT set_config('app.tenant_id', '', false)"))
            no_guc = await conn.scalar(text("SELECT count(*) FROM tickets"))
            check("未设置租户时返回 0 行", no_guc == 0, f"count={no_guc}")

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
    finally:
        await rw.dispose()
        async with engine().connect() as conn:
            await conn.execute(text("DELETE FROM tickets WHERE id = :i"), {"i": b_ticket})
            await conn.execute(text("DELETE FROM tenants WHERE id = :i"), {"i": b_tenant})
            await conn.commit()

    print("\nRLS CHECK", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
