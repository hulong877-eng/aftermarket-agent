"""调试查询：tickets 与 refunds 的对应关系。"""
from __future__ import annotations

import asyncio

from sqlalchemy import text

from shared.db import session_factory


async def main() -> None:
    async with session_factory()() as db:
        print("== refunds join tickets ==")
        rows = (
            await db.execute(
                text(
                    "SELECT t.id, t.status, r.id AS refund_id, r.amount "
                    "FROM refunds r JOIN tickets t ON t.id = r.ticket_id LIMIT 5"
                )
            )
        ).all()
        for r in rows:
            print(tuple(r))

        print("== ticket status counts ==")
        rows = (
            await db.execute(text("SELECT status, count(1) FROM tickets GROUP BY status"))
        ).all()
        for r in rows:
            print(tuple(r))

        print("== refund count ==")
        print((await db.execute(text("SELECT count(1) FROM refunds"))).scalar())

        print("== audit counts ==")
        for t in ("auth_audit", "business_audit"):
            n = (await db.execute(text(f"SELECT count(1) FROM {t}"))).scalar()
            print(t, n)

        print("== demo tenant refund dates ==")
        rows = (
            await db.execute(
                text(
                    "SELECT CURRENT_DATE, count(1), min(created_at), max(created_at) "
                    "FROM refunds WHERE tenant_id = (SELECT id FROM tenants WHERE name='demo-shop')"
                )
            )
        ).all()
        for r in rows:
            print(tuple(r))
        rows = (
            await db.execute(
                text(
                    "SELECT created_at::date, count(1) FROM refunds "
                    "WHERE tenant_id = (SELECT id FROM tenants WHERE name='demo-shop') "
                    "GROUP BY created_at::date ORDER BY 1"
                )
            )
        ).all()
        for r in rows:
            print("date", tuple(r))
        rows = (
            await db.execute(
                text(
                    "SELECT r.ticket_id, t.id, t.status, t.type "
                    "FROM refunds r LEFT JOIN tickets t ON t.id = r.ticket_id "
                    "WHERE r.tenant_id = (SELECT id FROM tenants WHERE name='demo-shop') LIMIT 10"
                )
            )
        ).all()
        for r in rows:
            print(tuple(r))


if __name__ == "__main__":
    asyncio.run(main())
