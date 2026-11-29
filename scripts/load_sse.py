"""100 并发 SSE 压测（在容器内运行，用录制消息避免打模型）。

用法：
  docker compose exec -T -e BASE=http://nginx gateway python -m scripts.load_sse
"""
from __future__ import annotations

import asyncio
import os
import statistics
import time
import uuid

import httpx
from sqlalchemy import text

from shared.db import session_factory

BASE = os.environ.get("BASE", "http://127.0.0.1:8080")
N = int(os.environ.get("N", "100"))
CONTENT = "七天无理由自签收次日起 7 天内可申请，商品需未使用、不影响二次销售。（来源：refund-policy.md）"


async def seed_conversations(n: int) -> list[str]:
    cids: list[str] = []
    async with session_factory()() as db:
        tenant = (await db.execute(text("SELECT id FROM tenants WHERE name='demo-shop'"))).first()
        user = (await db.execute(text("SELECT id FROM users WHERE email='demo@example.com'"))).first()
        if not tenant or not user:
            raise RuntimeError("先执行 make seed")
        for i in range(n):
            cid = str(uuid.uuid4())
            await db.execute(
                text("INSERT INTO conversations (id, tenant_id, user_id, title) VALUES (:c,:t,:u,:ti)"),
                {"c": cid, "t": tenant[0], "u": user[0], "ti": f"load-{i}"},
            )
            await db.execute(
                text(
                    "INSERT INTO messages (conversation_id, role, content, sender_type) "
                    "VALUES (:c,'assistant',:content,'bot')"
                ),
                {"c": cid, "content": CONTENT},
            )
            cids.append(cid)
        await db.commit()
    return cids


async def main() -> int:
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post(f"{BASE}/v1/auth/login",
                         json={"email": "demo@example.com", "password": "demo12345"})
        token = r.json()["access_token"]

    cids = await seed_conversations(N)
    headers = {"Authorization": f"Bearer {token}"}
    durations: list[float] = []
    events = 0
    errors: list[str] = []

    async def one(cid: str) -> None:
        nonlocal events
        t0 = time.perf_counter()
        got = 0
        try:
            async with httpx.AsyncClient(timeout=60) as c:
                async with c.stream("GET", f"{BASE}/v1/chat/stream/{cid}?after=0", headers=headers) as resp:
                    if resp.status_code != 200:
                        errors.append(f"status {resp.status_code}")
                        return
                    async for chunk in resp.aiter_bytes():
                        if chunk:
                            got += 1
        except Exception as e:  # noqa: BLE001
            errors.append(str(e)[:80])
            return
        if got == 0:
            errors.append("empty stream")
            return
        durations.append(time.perf_counter() - t0)
        events += got

    t0 = time.perf_counter()
    await asyncio.gather(*(one(cid) for cid in cids))
    elapsed = time.perf_counter() - t0

    durations.sort()
    p95 = durations[int(len(durations) * 0.95) - 1] if durations else 0
    print(f"connections={N} success={len(durations)} errors={len(errors)} elapsed={elapsed:.2f}s")
    print(f"chunks={events} avg={statistics.mean(durations):.3f}s p95={p95:.3f}s")
    if errors:
        print("error samples:", errors[:3])
    ok = len(durations) >= int(N * 0.99) and not errors
    print("SSE LOAD", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
