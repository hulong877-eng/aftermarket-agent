"""测量 knowledge 冷启动后首次检索耗时（含模型加载）。"""
from __future__ import annotations

import time

import httpx

BASE = "http://127.0.0.1:8080"


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=300) as c:
        tok = c.post("/v1/auth/login",
                     json={"email": "demo@example.com", "password": "demo12345"}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        t0 = time.perf_counter()
        r = c.post("/v1/knowledge/search", json={"query": "退款多久到账", "top_k": 3}, headers=h)
        cold = time.perf_counter() - t0
        print(f"first_search_after_restart={cold:.2f}s status={r.status_code} hits={len(r.json().get('hits', []))}")
        t1 = time.perf_counter()
        c.post("/v1/knowledge/search", json={"query": "物流几天", "top_k": 3}, headers=h)
        print(f"second_search={time.perf_counter() - t1:.3f}s")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
