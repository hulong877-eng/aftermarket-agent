"""CI 工具超时端到端：chaos timeout 打物流，政策查询不受影响。"""
from __future__ import annotations

import os
import time

import httpx

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8080")
ADMIN = os.environ.get("E2E_ADMIN", "http://127.0.0.1:18001")
METRICS = os.environ.get("METRICS_URL", "http://127.0.0.1:18001/metrics")


def metric(name: str, **labels: str) -> float:
    text = httpx.get(METRICS, timeout=5).text
    total = 0.0
    for line in text.splitlines():
        if not line.startswith(name + "{"):
            continue
        label_part, _, value = line.partition("}")
        if all(f'{k}="{v}"' in label_part for k, v in labels.items()):
            total += float(value.strip())
    return total


def main() -> int:
    with httpx.Client(timeout=30) as c:
        admin = c.post(f"{BASE}/v1/auth/login",
                       json={"email": "admin@example.com", "password": "admin12345"})
        admin.raise_for_status()
        ah = {"Authorization": f"Bearer {admin.json()['access_token']}"}
        guest = c.post(f"{BASE}/v1/auth/guest")
        guest.raise_for_status()
        dh = {"Authorization": f"Bearer {guest.json()['access_token']}"}

        before_timeout = metric("tool_calls_total", tool="get_shipment", status="timeout")
        before_ok = metric("tool_calls_total", tool="search_policy", status="ok")

        chaos = c.post(f"{ADMIN}/admin/chaos", json={"mode": "timeout", "duration": 60}, headers=ah)
        assert chaos.status_code == 200, chaos.text
        try:
            r1 = c.post(f"{BASE}/v1/chat/messages", headers=dh,
                        json={"text": "查下 A1001 的物流"})
            assert r1.status_code == 201, r1.text
            a1 = r1.json().get("answer", "")
            assert any(w in a1 for w in ("失败", "暂时", "转人工")), a1

            t0 = time.perf_counter()
            r2 = c.post(f"{BASE}/v1/chat/messages", headers=dh,
                        json={"text": "七天无理由怎么算？"})
            policy_ms = (time.perf_counter() - t0) * 1000
            assert r2.status_code == 201, r2.text
            a2 = r2.json().get("answer", "")
            assert "失败" not in a2, a2
        finally:
            c.post(f"{ADMIN}/admin/chaos", json={"mode": "off", "duration": 0}, headers=ah)

        time.sleep(2)
        after_timeout = metric("tool_calls_total", tool="get_shipment", status="timeout")
        after_ok = metric("tool_calls_total", tool="search_policy", status="ok")
        assert after_timeout > before_timeout, (before_timeout, after_timeout)
        assert after_ok > before_ok, (before_ok, after_ok)
        print(f"tool_timeout PASS get_shipment=timeout search_policy=ok http=201 policy_ms={policy_ms:.0f}")
        print("tool_isolation PASS slow_tool_did_not_block_policy")

        # 同一轮并行：物流超时 + 政策正常
        chaos = c.post(f"{ADMIN}/admin/chaos", json={"mode": "timeout", "duration": 60}, headers=ah)
        assert chaos.status_code == 200, chaos.text
        try:
            t0 = time.perf_counter()
            r = c.post(f"{BASE}/v1/chat/messages", headers=dh,
                       json={"text": "帮我查下 A1001 的物流，另外七天无理由怎么算？"})
            elapsed_ms = (time.perf_counter() - t0) * 1000
            assert r.status_code == 201, r.text
            answer = r.json().get("answer", "")
            assert any(w in answer for w in ("失败", "暂时", "转人工", "超时")), answer
            assert ".md" in answer, answer
            assert elapsed_ms < 2500, elapsed_ms
        finally:
            c.post(f"{ADMIN}/admin/chaos", json={"mode": "off", "duration": 0}, headers=ah)
        print(f"parallel_turn_ms={elapsed_ms:.0f} policy_ok=true shipment_timeout=true")
        print("tool_parallel PASS")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
