"""故障演练：order 注入 503，验证 Agent 降级而不是 500。"""
from __future__ import annotations

import os
import sys
import time

import httpx

BASE = os.environ.get("BASE", "http://127.0.0.1:8080")
ADMIN_BASE = os.environ.get("ADMIN_BASE", "http://127.0.0.1:18001")


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=120) as c, httpx.Client(base_url=ADMIN_BASE, timeout=20) as admin:
        tok = c.post("/v1/auth/login",
                     json={"email": "demo@example.com", "password": "demo12345"}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        admin_h = {"Authorization": "Bearer " + c.post(
            "/v1/auth/login", json={"email": "admin@example.com", "password": "admin12345"}
        ).json()["access_token"]}

        admin.post("/admin/chaos", json={"mode": "error", "duration": 60}, headers=admin_h)
        try:
            t0 = time.perf_counter()
            r = c.post("/v1/chat/messages", json={"text": "帮我查下 A1001 的物流"}, headers=h)
            elapsed = time.perf_counter() - t0
            body = r.json() if r.status_code == 201 else {}
            answer = body.get("answer", "")
            print(f"status={r.status_code} elapsed={elapsed:.2f}s answer={answer[:120]}")
            ok = r.status_code == 201 and bool(answer)
        finally:
            admin.post("/admin/chaos", json={"mode": "off", "duration": 0}, headers=admin_h)

        r3 = c.get("/v1/orders/A1001", headers=h)
        print("after chaos off, order status:", r3.status_code)
        ok = ok and r3.status_code == 200
        print("CHAOS DRILL", "PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
