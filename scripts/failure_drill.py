"""故障演练：退款执行连续失败 3 次 → 工单 REFUND_FAILED + 死信。

前提：make up + make seed；A1004 尚未退款。
管理接口只绑定 127.0.0.1:18001，公网不可达。
"""
from __future__ import annotations

import os
import time

import httpx

BASE = os.environ.get("BASE", "http://127.0.0.1:8080")
ADMIN_BASE = os.environ.get("ADMIN_BASE", "http://127.0.0.1:18001")


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=20) as c, httpx.Client(base_url=ADMIN_BASE, timeout=20) as admin:
        tok = c.post("/v1/auth/login",
                     json={"email": "demo@example.com", "password": "demo12345"}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        admin_token = c.post("/v1/auth/login",
                             json={"email": "admin@example.com", "password": "admin12345"})
        admin_h = {"Authorization": f"Bearer {admin_token.json()['access_token']}"}
        boss = {"Authorization": "Bearer " + c.post(
            "/v1/auth/login", json={"email": "boss@example.com", "password": "boss12345"}
        ).json()["access_token"]}

        admin.post("/admin/chaos", json={"mode": "off", "duration": 0}, headers=admin_h)

        r = c.post("/v1/tickets", json={"order_no": "A1004", "type": "refund", "reason": "故障演练"},
                   headers={**h, "Idempotency-Key": f"fail-{int(time.time())}"})
        if r.status_code != 201:
            print("create failed:", r.status_code, r.text[:120])
            return 1
        tid = r.json()["ticket_id"]
        print("ticket:", tid, r.json()["status"])

        admin.post("/admin/chaos", json={"mode": "error", "duration": 90}, headers=admin_h)
        r = c.post(f"/v1/tickets/{tid}/approve",
                   json={"decision": "approve", "note": "演练"}, headers=boss)
        print("approve:", r.status_code, r.text[:80])

        status = "?"
        for _ in range(60):
            time.sleep(1)
            t = c.get(f"/v1/tickets/{tid}", headers=h).json()
            status = t["status"]
            if status in ("REFUND_FAILED", "REFUNDED"):
                break
        print("final status:", status)

        admin.post("/admin/chaos", json={"mode": "off", "duration": 0}, headers=admin_h)
        ok = status == "REFUND_FAILED"
        print("FAILURE DRILL", "PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
