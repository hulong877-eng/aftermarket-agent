"""不同 Idempotency-Key、同一业务键并发：唯一约束兜底后应返回同一张单，而不是 500。"""
from __future__ import annotations

import concurrent.futures
import os
import threading
import uuid

import httpx
import pytest

BASE = os.environ.get("E2E_BASE", "")
ADMIN = os.environ.get("E2E_ADMIN", "http://127.0.0.1:18001")

pytestmark = pytest.mark.skipif(not BASE, reason="需要 E2E_BASE")


def test_same_business_key_two_http_keys():
    with httpx.Client(timeout=20) as c:
        demo = c.post(f"{BASE}/v1/auth/login",
                      json={"email": "demo@example.com", "password": "demo12345"}).json()
        admin = c.post(f"{BASE}/v1/auth/login",
                       json={"email": "admin@example.com", "password": "admin12345"}).json()
        order = c.post(f"{ADMIN}/admin/orders", json={"amount": 899.0},
                       headers={"Authorization": f"Bearer {admin['access_token']}"})
        assert order.status_code == 201, order.text
        order_no = order.json()["order_no"]
        token = demo["access_token"]

        barrier = threading.Barrier(2)

        def submit(key: str):
            barrier.wait(timeout=10)
            return c.post(f"{BASE}/v1/tickets",
                          json={"order_no": order_no, "type": "refund", "reason": "并发业务键"},
                          headers={"Authorization": f"Bearer {token}",
                                   "Idempotency-Key": key})

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            rs = list(pool.map(submit, [f"biz-{uuid.uuid4()}", f"biz-{uuid.uuid4()}"]))

    assert [r.status_code for r in rs].count(500) == 0, [r.text for r in rs]
    assert all(r.status_code in (200, 201) for r in rs), [r.text for r in rs]
    ids = {r.json()["ticket_id"] for r in rs}
    assert len(ids) == 1, ids
