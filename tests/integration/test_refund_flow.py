"""退款链路集成测试：需要已部署的栈（docker compose up + seed）。

用法：
    E2E_BASE=http://127.0.0.1:8080 E2E_ADMIN=http://127.0.0.1:18001 pytest -q tests/integration
未设置 E2E_BASE 时自动跳过，不拖慢单测。
"""
from __future__ import annotations

import os
import time

import httpx
import pytest

BASE = os.environ.get("E2E_BASE", "")
ADMIN = os.environ.get("E2E_ADMIN", "http://127.0.0.1:18001")

pytestmark = pytest.mark.skipif(not BASE, reason="需要 E2E_BASE，且栈已启动")


def _token(c: httpx.Client, email: str, password: str) -> dict:
    r = c.post(f"{BASE}/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_small_refund_reaches_refunded():
    with httpx.Client(timeout=15) as c, httpx.Client(base_url=ADMIN, timeout=10) as admin:
        demo = _token(c, "demo@example.com", "demo12345")
        admin_h = _token(c, "admin@example.com", "admin12345")

        order = admin.post("/admin/orders", json={"amount": 19.9}, headers=admin_h)
        assert order.status_code == 201, order.text
        order_no = order.json()["order_no"]

        r = c.post(f"{BASE}/v1/tickets",
                   json={"order_no": order_no, "type": "refund", "reason": "集成测试"},
                   headers={**demo, "Idempotency-Key": f"e2e-{time.time()}"})
        assert r.status_code == 201, r.text
        ticket_id = r.json()["ticket_id"]
        assert r.json()["status"] == "APPROVED"

        deadline = time.time() + 30
        status = ""
        while time.time() < deadline:
            t = c.get(f"{BASE}/v1/tickets/{ticket_id}", headers=demo)
            status = t.json()["status"] if t.status_code == 200 else ""
            if status in ("REFUNDED", "REFUND_FAILED"):
                break
            time.sleep(1)
        assert status == "REFUNDED", f"最终状态 {status}"


def test_refund_failure_marks_failed():
    """order 持续 503 → worker 重试耗尽 → 工单 REFUND_FAILED（不是卡在 APPROVED）。

    先建 899 元工单进入 WAIT_APPROVAL，再注入故障，最后审批触发退款，
    避免 chaos 影响建单/审批前的订单查询。
    """
    with httpx.Client(timeout=15) as c, httpx.Client(base_url=ADMIN, timeout=10) as admin:
        demo = _token(c, "demo@example.com", "demo12345")
        admin_h = _token(c, "admin@example.com", "admin12345")
        boss = _token(c, "boss@example.com", "boss12345")

        order = admin.post("/admin/orders", json={"amount": 899.0}, headers=admin_h)
        assert order.status_code == 201, order.text
        order_no = order.json()["order_no"]

        r = c.post(f"{BASE}/v1/tickets",
                   json={"order_no": order_no, "type": "refund", "reason": "E2E 失败演练"},
                   headers={**demo, "Idempotency-Key": f"e2e-fail-{time.time()}"})
        assert r.status_code == 201, r.text
        assert r.json()["status"] == "WAIT_APPROVAL", r.text
        ticket_id = r.json()["ticket_id"]

        admin.post("/admin/chaos", json={"mode": "error", "duration": 120}, headers=admin_h)
        try:
            approve = c.post(f"{BASE}/v1/tickets/{ticket_id}/approve",
                             json={"decision": "approve", "note": "演练"}, headers=boss)
            assert approve.status_code == 200, approve.text

            deadline = time.time() + 60
            status = ""
            while time.time() < deadline:
                t = c.get(f"{BASE}/v1/tickets/{ticket_id}", headers=demo)
                status = t.json()["status"] if t.status_code == 200 else ""
                if status == "REFUND_FAILED":
                    break
                time.sleep(1)
            assert status == "REFUND_FAILED", f"最终状态 {status}"
        finally:
            admin.post("/admin/chaos", json={"mode": "off", "duration": 0}, headers=admin_h)
