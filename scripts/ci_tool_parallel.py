"""同轮并行验收：物流工具 chaos timeout，政策工具正常，整轮耗时接近最慢工具。"""
from __future__ import annotations

import os
import time

import httpx

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8080")
ADMIN = os.environ.get("E2E_ADMIN", "http://127.0.0.1:18001")


def main() -> int:
    with httpx.Client(timeout=30) as c:
        admin = c.post(f"{BASE}/v1/auth/login",
                       json={"email": "admin@example.com", "password": "admin12345"})
        admin.raise_for_status()
        ah = {"Authorization": f"Bearer {admin.json()['access_token']}"}
        guest = c.post(f"{BASE}/v1/auth/guest")
        assert guest.status_code in (200, 201), guest.text
        gh = {"Authorization": f"Bearer {guest.json()['access_token']}"}

        chaos = c.post(f"{ADMIN}/admin/chaos", json={"mode": "timeout", "duration": 60}, headers=ah)
        assert chaos.status_code == 200, chaos.text
        try:
            t0 = time.perf_counter()
            r = c.post(f"{BASE}/v1/chat/messages", headers=gh,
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
