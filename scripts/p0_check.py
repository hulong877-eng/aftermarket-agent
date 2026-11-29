"""P0 安全自检：在容器网络内验证，不依赖公网。

用法：
    docker compose --project-directory . -f deploy/compose.yml \
      exec -T gateway python -m scripts.p0_check
"""
from __future__ import annotations

import asyncio
import sys
import uuid

import grpc
import httpx

from shared.proto import knowledge_pb2 as pb
from shared.proto import knowledge_pb2_grpc as pbg

ok = True
WRONG = "wrong-token-" + "x" * 40
NGINX = "http://nginx"


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok
    print(("PASS  " if cond else "FAIL  ") + name + (f"  {extra}" if extra else ""))
    ok = ok and cond


async def main() -> int:
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(
            "http://agent:8000/v1/agent/run",
            json={"conversation_id": str(uuid.uuid4()), "tenant_id": str(uuid.uuid4()),
                  "user_id": str(uuid.uuid4()), "text": "hi"},
            headers={"X-Internal-Token": WRONG},
        )
        check("agent 拒绝错误内部令牌", r.status_code == 401, f"status={r.status_code}")

        r = await c.get(
            f"http://agent:8000/v1/agent/state/{uuid.uuid4()}",
            headers={"X-Internal-Token": WRONG, "X-Tenant-Id": str(uuid.uuid4())},
        )
        check("agent state 拒绝错误内部令牌", r.status_code == 401, f"status={r.status_code}")

        # 跨租户：新注册租户经 nginx 访问 demo 的订单，必须 404（不是路由缺失）
        email = f"p0-{uuid.uuid4().hex[:8]}@example.com"
        r = await c.post(f"{NGINX}/v1/auth/register",
                         json={"email": email, "password": "p0check12345", "tenant_name": "p0"})
        check("注册临时租户", r.status_code == 201, f"status={r.status_code}")
        if r.status_code == 201:
            tok = r.json()["access_token"]
            h = {"Authorization": f"Bearer {tok}"}
            r2 = await c.get(f"{NGINX}/v1/orders/A1001", headers=h)
            check("跨租户订单 404", r2.status_code == 404, f"status={r2.status_code}")

            # 跨租户接管：直接构造 A 的会话（不依赖模型），B 租户必须拿不到
            from sqlalchemy import text

            from shared.db import session_factory

            cid_a = None
            async with session_factory()() as db:
                row = (await db.execute(text(
                    "SELECT t.id, u.id FROM tenants t JOIN users u ON u.tenant_id = t.id "
                    "WHERE t.name = 'demo-shop' AND u.email = 'demo@example.com'"
                ))).first()
                if row:
                    cid_a = str(uuid.uuid4())
                    await db.execute(text(
                        "INSERT INTO conversations (id, tenant_id, user_id, title) "
                        "VALUES (:id, :t, :u, 'p0 cross-tenant')"
                    ), {"id": cid_a, "t": str(row[0]), "u": str(row[1])})
                    await db.commit()

            if cid_a:
                r4 = await c.post(f"{NGINX}/v1/handoff/{cid_a}/request", headers=h)
                check("跨租户 handoff 被拒", r4.status_code in (403, 404), f"status={r4.status_code}")
                async with session_factory()() as db:
                    await db.execute(text("DELETE FROM conversations WHERE id = :id"), {"id": cid_a})
                    await db.commit()
            else:
                check("跨租户 handoff 被拒", False, "demo 租户/用户不存在")

    channel = grpc.aio.insecure_channel("knowledge:50051")
    stub = pbg.KnowledgeServiceStub(channel)
    try:
        await stub.Search(pb.SearchRequest(query="七天无理由", top_k=1),
                          metadata=(("x-tenant-id", str(uuid.uuid4())),), timeout=3)
        check("gRPC 无令牌被拒", False, "调用居然成功")
    except grpc.aio.AioRpcError as e:
        check("gRPC 无令牌被拒", e.code() == grpc.StatusCode.UNAUTHENTICATED, str(e.code()))
    finally:
        await channel.close()

    print("\nP0 CHECK", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
