"""支付回调 E2E：验签、时间窗、去重、乱序。"""
from __future__ import annotations

import os
import time
import uuid

import httpx
import pytest

from shared.webhook import sign

BASE = os.environ.get("E2E_BASE", "")
ADMIN = os.environ.get("E2E_ADMIN", "http://127.0.0.1:18001")
SECRET = os.environ.get("PAYMENT_MOCK_SECRET", "")
INTERNAL = os.environ.get("INTERNAL_TOKEN", "")

pytestmark = pytest.mark.skipif(
    not BASE or not SECRET or not INTERNAL,
    reason="需要 E2E_BASE / PAYMENT_MOCK_SECRET / INTERNAL_TOKEN",
)


def _token(c: httpx.Client, email: str, password: str) -> dict:
    r = c.post(f"{BASE}/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _callback(c: httpx.Client, tenant: str, body: bytes, ts: str | None = None):
    ts = ts or str(int(time.time()))
    return c.post(
        f"{ADMIN}/internal/payments/mock-callback",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Internal-Token": INTERNAL,
            "X-Tenant-Id": tenant,
            "X-Timestamp": ts,
            "X-Signature": sign(SECRET, ts, body),
        },
    )


def test_callback_signature_dedupe_and_ordering():
    with httpx.Client(timeout=20) as c:
        demo = _token(c, "demo@example.com", "demo12345")
        admin_tok = _token(c, "admin@example.com", "admin12345")
        boss = _token(c, "boss@example.com", "boss12345")
        tenant = demo["tenant_id"]
        ah = {"Authorization": f"Bearer {admin_tok['access_token']}"}
        dh = {"Authorization": f"Bearer {demo['access_token']}"}

        order = c.post(f"{ADMIN}/admin/orders", json={"amount": 899.0}, headers=ah)
        assert order.status_code == 201, order.text
        order_no = order.json()["order_no"]

        ticket = c.post(f"{BASE}/v1/tickets",
                        json={"order_no": order_no, "type": "refund", "reason": "回调测试"},
                        headers={**dh, "Idempotency-Key": f"cb-{uuid.uuid4()}"})
        assert ticket.status_code == 201, ticket.text
        tid = ticket.json()["ticket_id"]
        approve = c.post(f"{BASE}/v1/tickets/{tid}/approve",
                         json={"decision": "approve", "note": "ok"},
                         headers={"Authorization": f"Bearer {boss['access_token']}"})
        assert approve.status_code == 200, approve.text

        refund_id = None
        deadline = time.time() + 30
        while time.time() < deadline:
            rows = c.get(f"{ADMIN}/internal/refunds", params={"day": time.strftime("%Y-%m-%d")},
                         headers={"X-Internal-Token": INTERNAL, "X-Tenant-Id": tenant})
            if rows.status_code == 200:
                for r in rows.json().get("items", []):
                    if r["ticket_id"] == tid:
                        refund_id = r["id"]
                        break
            if refund_id:
                break
            time.sleep(1)
        assert refund_id, "退款未生成"

        event_id = f"evt-{uuid.uuid4()}"
        payload = (f'{{"event_id":"{event_id}","refund_id":"{refund_id}",'
                   '"status":"SUCCESS","version":2}').encode()

        bad = c.post(f"{ADMIN}/internal/payments/mock-callback", content=payload,
                     headers={"Content-Type": "application/json", "X-Internal-Token": INTERNAL,
                              "X-Tenant-Id": tenant, "X-Timestamp": str(int(time.time())),
                              "X-Signature": "bad"})
        assert bad.status_code == 401, bad.text

        old_ts = str(int(time.time()) - 600)
        expired = c.post(f"{ADMIN}/internal/payments/mock-callback", content=payload,
                         headers={"Content-Type": "application/json", "X-Internal-Token": INTERNAL,
                                  "X-Tenant-Id": tenant, "X-Timestamp": old_ts,
                                  "X-Signature": sign(SECRET, old_ts, payload)})
        assert expired.status_code == 401, expired.text

        first = _callback(c, tenant, payload)
        assert first.status_code == 200 and first.json().get("applied") is True, first.text
        dup = _callback(c, tenant, payload)
        assert dup.status_code == 200 and dup.json().get("deduped") is True, dup.text

        stale_event = f"evt-stale-{uuid.uuid4()}"
        stale_body = (f'{{"event_id":"{stale_event}","refund_id":"{refund_id}",'
                      '"status":"SUCCESS","version":1}').encode()
        stale = _callback(c, tenant, stale_body)
        assert stale.status_code == 200 and stale.json().get("stale") is True, stale.text

        newer_event = f"evt-new-{uuid.uuid4()}"
        newer_body = (f'{{"event_id":"{newer_event}","refund_id":"{refund_id}",'
                      '"status":"SUCCESS","version":3}').encode()
        newer = _callback(c, tenant, newer_body)
        assert newer.status_code == 200 and newer.json().get("applied") is True, newer.text
