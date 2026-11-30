"""并发幂等压测：1000 次同键请求，应只产生 1 张工单 / 1 笔退款。

用法：python scripts/bench/load_idempotency.py [订单号]
"""
from __future__ import annotations

import asyncio
import sys
import time

import httpx

BASE = "http://127.0.0.1:8080"
ORDER = sys.argv[1] if len(sys.argv) > 1 else "A1005"
KEY = f"load-{ORDER}-{int(time.time())}"
N = 1000
CONC = 25


async def login(client: httpx.AsyncClient) -> str:
    r = await client.post("/v1/auth/login", json={"email": "demo@example.com", "password": "demo12345"})
    r.raise_for_status()
    return r.json()["access_token"]


async def main() -> int:
    async with httpx.AsyncClient(base_url=BASE, timeout=30) as c:
        token = await login(c)
        headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": KEY}
        body = {"order_no": ORDER, "type": "refund", "reason": "幂等压测"}

        sem = asyncio.Semaphore(CONC)
        tickets: set[str] = set()
        statuses: dict[str, int] = {}
        errors: list[str] = []

        async def one() -> None:
            async with sem:
                try:
                    r = await c.post("/v1/tickets", json=body, headers=headers)
                    statuses[str(r.status_code)] = statuses.get(str(r.status_code), 0) + 1
                    if r.status_code in (200, 201):
                        tickets.add(r.json()["ticket_id"])
                    else:
                        errors.append(f"{r.status_code}: {r.text[:80]}")
                except Exception as e:  # noqa: BLE001
                    errors.append(str(e)[:80])

        t0 = time.perf_counter()
        await asyncio.gather(*(one() for _ in range(N)))
        elapsed = time.perf_counter() - t0

        print(f"requests={N} concurrency={CONC} elapsed={elapsed:.2f}s")
        print(f"status codes: {statuses}")
        print(f"distinct ticket ids: {len(tickets)} -> {sorted(tickets)[:3]}")
        if errors:
            print(f"errors: {len(errors)} example={errors[0]}")

        r = await c.get(f"/v1/tickets?order_no={ORDER}&limit=100", headers=headers)
        rows = r.json()["items"]
        print(f"tickets in db for {ORDER}: {len(rows)}")

        refunds: list[dict] = []
        if len(tickets) == 1:
            ticket_id = next(iter(tickets))
            deadline = time.perf_counter() + 10
            while time.perf_counter() < deadline:
                detail = await c.get(f"/v1/tickets/{ticket_id}", headers=headers)
                if detail.status_code == 200:
                    refunds = detail.json().get("refunds", [])
                    if refunds:
                        break
                await asyncio.sleep(0.5)
            print(f"refunds in db for ticket {ticket_id}: {len(refunds)}")

        ok = len(tickets) == 1 and len(rows) == 1 and len(refunds) == 1 and not errors
        print("IDEMPOTENCY", "PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
