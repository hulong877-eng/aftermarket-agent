"""端到端冒烟：healthz → 注册 → 登录 → 查单 → 故障降级 → 退款。

用法：make smoke（需要 make up + make seed）
admin 接口只绑定 127.0.0.1:18001；DEMO_MODE=0 时自动跳过造单/故障注入并提示。
"""
from __future__ import annotations

import os
import sys
import time

import httpx

BASE = os.environ.get("BASE", "http://127.0.0.1:8080")
ADMIN_BASE = os.environ.get("ADMIN_BASE", "http://127.0.0.1:18001")
ok = True


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok
    print(("PASS  " if cond else "FAIL  ") + name + (f"  {extra}" if extra else ""))
    ok = ok and cond


def login(c: httpx.Client, email: str, password: str) -> dict | None:
    r = c.post(f"{BASE}/v1/auth/login", json={"email": email, "password": password})
    if r.status_code != 200:
        print(f"WARN  {email} 登录失败：{r.text[:80]}")
        return None
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def wait_status(c: httpx.Client, headers: dict, ticket_id: str, targets: set[str], timeout: float = 20) -> str:
    deadline = time.time() + timeout
    status = "?"
    while time.time() < deadline:
        r = c.get(f"{BASE}/v1/tickets/{ticket_id}", headers=headers)
        if r.status_code == 200:
            status = r.json()["status"]
            if status in targets:
                return status
        time.sleep(0.5)
    return status


def main() -> int:
    with httpx.Client(timeout=10) as c, httpx.Client(base_url=ADMIN_BASE, timeout=10) as admin:
        r = c.get(f"{BASE}/healthz")
        check("healthz", r.status_code == 200, r.text[:80])

        email = f"smoke-{int(time.time())}@example.com"
        r = c.post(f"{BASE}/v1/auth/register",
                   json={"email": email, "password": "smoke12345", "tenant_name": "smoke"})
        check("register", r.status_code == 201, r.text[:120])
        if r.status_code != 201:
            return 1
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = c.get(f"{BASE}/v1/me", headers=headers)
        check("me", r.status_code == 200 and r.json()["role"] == "admin", r.text[:80])
        r = c.get(f"{BASE}/v1/orders/A1001", headers=headers)
        check("cross-tenant 404", r.status_code == 404, r.text[:80])

        demo = login(c, "demo@example.com", "demo12345")
        boss = login(c, "boss@example.com", "boss12345")
        admin_h = login(c, "admin@example.com", "admin12345")
        if demo is None or boss is None or admin_h is None:
            print("WARN  演示账号未就绪：先执行 make seed")
            print("\nSMOKE", "PASS" if ok else "FAIL")
            return 0 if ok else 1

        r = c.get(f"{BASE}/v1/orders/A1001", headers=demo)
        check("order query", r.status_code == 200, r.text[:100])
        r = c.get(f"{BASE}/v1/shipments/A1001", headers=demo)
        check("shipment query", r.status_code == 200, r.text[:100])

        # 造单探测 DEMO_MODE；关闭时跳过演练，不把脚本跑崩
        probe = admin.post("/admin/orders", json={"amount": 59.9}, headers=admin_h)
        demo_enabled = probe.status_code == 201
        if not demo_enabled:
            print("SKIP  DEMO_MODE=0：跳过故障注入与退款演练；需要时设 DEMO_MODE=1 后重跑")
        else:
            small_no = probe.json()["order_no"]
            large_no = admin.post("/admin/orders", json={"amount": 899.0}, headers=admin_h).json()["order_no"]

            admin.post("/admin/chaos", json={"mode": "error", "duration": 3}, headers=admin_h)
            r = c.get(f"{BASE}/v1/orders/A1001", headers=demo)
            check("chaos error -> 503", r.status_code == 503, r.text[:80])
            admin.post("/admin/chaos", json={"mode": "off", "duration": 0}, headers=admin_h)
            r = c.get(f"{BASE}/v1/orders/A1001", headers=demo)
            check("chaos off -> 200", r.status_code == 200, r.text[:60])

            key = f"smoke-{int(time.time())}-small"
            r = c.post(f"{BASE}/v1/tickets", json={"order_no": small_no, "type": "refund", "reason": "冒烟小额"},
                       headers={**demo, "Idempotency-Key": key})
            check("ticket create (small)", r.status_code in (201, 409), r.text[:100])
            if r.status_code == 201:
                tid = r.json()["ticket_id"]
                check("small auto-approved", r.json()["status"] == "APPROVED", r.text[:80])
                r2 = c.post(f"{BASE}/v1/tickets", json={"order_no": small_no, "type": "refund", "reason": "冒烟小额"},
                            headers={**demo, "Idempotency-Key": key})
                check("idempotent replay", r2.status_code == 201
                      and r2.json()["ticket_id"] == tid and r2.json().get("replayed") is True,
                      r2.text[:100])
                final = wait_status(c, demo, tid, {"REFUNDED", "REFUND_FAILED"}, timeout=20)
                check("small refund done", final == "REFUNDED", f"status={final}")

            key2 = f"smoke-{int(time.time())}-large"
            r = c.post(f"{BASE}/v1/tickets", json={"order_no": large_no, "type": "refund", "reason": "冒烟大额"},
                       headers={**demo, "Idempotency-Key": key2})
            if r.status_code == 201:
                tid = r.json()["ticket_id"]
                check("large needs approval", r.json()["status"] == "WAIT_APPROVAL", r.text[:80])
                r = c.post(f"{BASE}/v1/tickets/{tid}/approve",
                           json={"decision": "approve", "note": "同意"}, headers=boss)
                check("approve as supervisor", r.status_code == 200, r.text[:80])
                r = c.post(f"{BASE}/v1/tickets/{tid}/approve",
                           json={"decision": "approve", "note": "x"}, headers=demo)
                check("consumer approve -> 403", r.status_code == 403, r.text[:80])
                final = wait_status(c, demo, tid, {"REFUNDED", "REFUND_FAILED"}, timeout=20)
                check("large refund done", final == "REFUNDED", f"status={final}")

    print("\nSMOKE", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
