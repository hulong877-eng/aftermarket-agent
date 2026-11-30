"""调试：直接读 order 退款列表。"""
from __future__ import annotations

import asyncio

from sqlalchemy import text

from services.order.service import list_refunds
from shared.db import system_session


async def main() -> None:
    async with system_session() as db:
        tenant = (await db.execute(text("SELECT id FROM tenants WHERE name='demo-shop'"))).scalar()
    items = await list_refunds(str(tenant))
    print("count", len(items))
    for i in items[:12]:
        print(i["ticket_id"], i["status"], i["amount"], i["created_at"])


if __name__ == "__main__":
    asyncio.run(main())
