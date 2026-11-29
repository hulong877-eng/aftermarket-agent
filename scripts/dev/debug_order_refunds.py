"""调试：直接调用 order 内部退款列表。"""
from __future__ import annotations

import asyncio
import os

import httpx
from sqlalchemy import text

from shared.db import session_factory


async def main() -> None:
    async with session_factory()() as db:
        tenant = (await db.execute(text("SELECT id FROM tenants WHERE name='demo-shop'"))).scalar()
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.get(
            "http://order:8000/internal/refunds",
            headers={"X-Internal-Token": os.environ["INTERNAL_TOKEN"],
                     "X-Tenant-Id": str(tenant)},
        )
    data = r.json()
    print("status", r.status_code, "count", len(data.get("items", [])))
    for i in data.get("items", [])[:12]:
        print(i["ticket_id"], i["status"], i["amount"], i["created_at"])


if __name__ == "__main__":
    asyncio.run(main())
