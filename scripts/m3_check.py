"""M3 验收：REST 检索 + gRPC 检索 + tenant 隔离。"""
from __future__ import annotations

import sys
from pathlib import Path

import grpc
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared.proto import knowledge_pb2 as pb  # noqa: E402
from shared.proto import knowledge_pb2_grpc as pbg  # noqa: E402

BASE = "http://127.0.0.1:8080"
GRPC = "127.0.0.1:50051"


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=120) as c:
        r = c.post("/v1/auth/login", json={"email": "demo@example.com", "password": "demo12345"})
        r.raise_for_status()
        login = r.json()
        token, tenant = login["access_token"], login["tenant_id"]
        h = {"Authorization": f"Bearer {token}"}

        r = c.post("/v1/knowledge/search", json={"query": "退款多久到账", "top_k": 3}, headers=h)
        print("REST search:", r.status_code)
        rest_hits = r.json().get("hits", [])
        print("  sources:", [(x["source"], x["score"]) for x in rest_hits])

        import time

        cold = time.perf_counter()
        c.post("/v1/knowledge/search", json={"query": "七天无理由", "top_k": 3}, headers=h)
        cold_s = time.perf_counter() - cold
        times = []
        for _ in range(10):
            t0 = time.perf_counter()
            c.post("/v1/knowledge/search", json={"query": "物流几天到", "top_k": 3}, headers=h)
            times.append(time.perf_counter() - t0)
        times.sort()
        avg = sum(times) / len(times) * 1000
        p95 = times[int(len(times) * 0.95) - 1] * 1000
        print(f"  cold={cold_s:.2f}s warm_avg={avg:.0f}ms p95={p95:.0f}ms")

        with grpc.insecure_channel(GRPC) as ch:
            stub = pbg.KnowledgeServiceStub(ch)
            health = stub.Health(pb.HealthRequest(), timeout=5)
            print("gRPC health:", health.status)
            resp = stub.Search(
                pb.SearchRequest(query="退款多久到账", top_k=3),
                metadata=(("x-tenant-id", tenant), ("x-trace-id", "m3-check")),
                timeout=10,
            )
            grpc_hits = [(c.source, round(c.score, 4)) for c in resp.chunks]
            print("gRPC hits:", grpc_hits)

            other = stub.Search(
                pb.SearchRequest(query="退款多久到账", top_k=3),
                metadata=(("x-tenant-id", "00000000-0000-0000-0000-000000000000"),),
                timeout=10,
            )
            print("other tenant hits:", len(other.chunks))

        ok = (
            health.status == "SERVING"
            and rest_hits and grpc_hits
            and rest_hits[0]["source"] == grpc_hits[0][0]
            and len(other.chunks) == 0
        )
        print("M3 CHECK", "PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
