"""CI 熔断端到端：3 个游客分摊 40 次请求，Prometheus 统计下游命中与短路。"""
from __future__ import annotations

import os
import time

import httpx

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8080")
ADMIN = os.environ.get("E2E_ADMIN", "http://127.0.0.1:18001")
PROM = os.environ.get("PROM_URL", "http://127.0.0.1:9090")
N = 40


def metric(query: str) -> float:
    with httpx.Client(timeout=5) as c:
        r = c.get(f"{PROM}/api/v1/query", params={"query": query})
        result = r.json()["data"]["result"]
    return float(result[0]["value"][1]) if result else 0.0


def main() -> int:
    with httpx.Client(timeout=30) as c:
        admin = c.post(f"{BASE}/v1/auth/login",
                       json={"email": "admin@example.com", "password": "admin12345"})
        admin.raise_for_status()
        ah = {"Authorization": f"Bearer {admin.json()['access_token']}"}

        tokens = []
        for _ in range(3):
            g = c.post(f"{BASE}/v1/auth/guest")
            assert g.status_code in (200, 201), g.text
            tokens.append(g.json()["access_token"])

        chaos = c.post(f"{ADMIN}/admin/chaos", json={"mode": "error", "duration": 90}, headers=ah)
        assert chaos.status_code == 200, chaos.text
        statuses = []
        try:
            for i in range(N):
                h = {"Authorization": f"Bearer {tokens[i % len(tokens)]}"}
                r = c.post(f"{BASE}/v1/chat/messages", headers=h,
                           json={"text": "查下 A1001 的物流"})
                statuses.append(r.status_code)
        finally:
            c.post(f"{ADMIN}/admin/chaos", json={"mode": "off", "duration": 0}, headers=ah)

        assert set(statuses) == {201}, statuses
        time.sleep(7)
        short = metric('increase(circuit_short_circuited_total{dep="order"}[3m])')
        hits = metric('sum(increase(http_requests_total{service="order",'
                      'route=~"/v1/(orders|shipments).*"}[3m]))')
        assert short > 0, short
        assert hits < N, (hits, N)
        ratio = short / N * 100
        print(f"downstream_hits={hits:.0f} total_requests={N} short_circuited={short:.0f}")
        print(f"circuit PASS open_ratio={ratio:.0f}%")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
