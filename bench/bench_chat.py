"""HTTP / Agent 链路基准：QPS、P50/P95/P99、LLM 调用占比。

用法（本机栈已启动）：
    python bench/bench_chat.py --n 120 --concurrency 12 --tenants 6

--tenants > 1 时用游客租户分散请求，绕开单租户约 30/min 的限流；
不修改服务端限流配置，测的仍是真实网关 + chat + agent 链路。
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import math
import statistics
import time

import httpx

BASE = "http://127.0.0.1:8080"
PROM = "http://127.0.0.1:9090"


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(p / 100 * len(ordered)) - 1))
    return ordered[idx]


async def prom(query: str) -> float | None:
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(f"{PROM}/api/v1/query", params={"query": query})
            data = r.json()["data"]["result"]
            return float(data[0]["value"][1]) if data else None
    except Exception:  # noqa: BLE001 - bench 不应因监控不可用失败
        return None


async def make_ctx(c: httpx.AsyncClient, token: str) -> tuple[str, str]:
    first = await c.post("/v1/chat/messages", headers={"Authorization": f"Bearer {token}"},
                         json={"conversation_id": None, "text": "七天无理由怎么算？"})
    first.raise_for_status()
    return token, first.json()["conversation_id"]


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=120)
    ap.add_argument("--concurrency", type=int, default=12)
    ap.add_argument("--tenants", type=int, default=1)
    args = ap.parse_args()

    async with httpx.AsyncClient(base_url=BASE, timeout=60) as c:
        tokens: list[str] = []
        if args.tenants == 1:
            login = await c.post("/v1/auth/login", json={
                "email": "demo@example.com", "password": "demo12345"})
            login.raise_for_status()
            tokens.append(login.json()["access_token"])
        else:
            for _ in range(args.tenants):
                g = await c.post("/v1/auth/guest")
                g.raise_for_status()
                tokens.append(g.json()["access_token"])

        ctxs = await asyncio.gather(*(make_ctx(c, t) for t in tokens))
        print(f"tenants={len(ctxs)}")

        sem = asyncio.Semaphore(args.concurrency)
        latencies: list[float] = []
        errors = 0
        statuses: dict[int, int] = {}
        counter = itertools.count()

        async def one() -> None:
            nonlocal errors
            async with sem:
                token, cid = ctxs[next(counter) % len(ctxs)]
                t0 = time.perf_counter()
                try:
                    r = await c.post("/v1/chat/messages",
                                     headers={"Authorization": f"Bearer {token}"},
                                     json={"conversation_id": cid, "text": "那退款多久到账？"})
                    statuses[r.status_code] = statuses.get(r.status_code, 0) + 1
                    if r.status_code >= 400:
                        errors += 1
                        return
                    latencies.append((time.perf_counter() - t0) * 1000)
                except Exception:  # noqa: BLE001
                    errors += 1
                    statuses[-1] = statuses.get(-1, 0) + 1

        t0 = time.perf_counter()
        await asyncio.gather(*(one() for _ in range(args.n)))
        elapsed = time.perf_counter() - t0

    ok = len(latencies)
    print(f"requests={args.n} concurrency={args.concurrency} ok={ok} errors={errors}")
    print(f"status codes: {statuses}")
    print(f"qps={ok / elapsed:.2f} elapsed={elapsed:.2f}s")
    if latencies:
        print(f"p50={pct(latencies, 50):.1f}ms p95={pct(latencies, 95):.1f}ms "
              f"p99={pct(latencies, 99):.1f}ms")
        print(f"mean={statistics.mean(latencies):.1f}ms")

    await asyncio.sleep(6)
    agent_p95 = await prom(
        "histogram_quantile(0.95, sum(rate(agent_turn_seconds_bucket[5m])) by (le))")
    llm_calls = await prom("sum(increase(llm_calls_total[5m]))")
    turns = await prom("sum(increase(agent_turns_total[5m]))")
    if agent_p95 is not None:
        print(f"agent_p95_prom={agent_p95 * 1000:.1f}ms")
    if llm_calls is not None and turns:
        print(f"llm_calls={llm_calls:.0f} turns={turns:.0f} ratio={llm_calls / turns:.2f}")
    else:
        print("llm_ratio=unavailable（Prometheus 未抓取到 llm_calls_total）")

    return 0 if ok and not errors else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
