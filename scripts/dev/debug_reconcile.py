"""打印对账完整结果。"""
from __future__ import annotations

import json

import httpx

BASE = "http://127.0.0.1:8080"


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=30) as c:
        tok = c.post("/v1/auth/login",
                     json={"email": "demo@example.com", "password": "demo12345"}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        r = c.post("/v1/tickets/reconcile", headers=h)
        print(r.status_code)
        print(json.dumps(r.json(), ensure_ascii=False, indent=2)[:1500])
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
