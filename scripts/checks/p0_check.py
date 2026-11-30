"""P0 安全自检：验证跨租户边界，不再验证内部令牌/gRPC。

用法：
    docker compose --project-directory . -f deploy/compose.yml \
      exec -T app python -m scripts.checks.p0_check
"""
from __future__ import annotations

import asyncio
import sys
import uuid

import httpx
from sqlalchemy import text

from shared.auth import create_access_token
from shared.db import system_session

ok = True
NGINX = "http://nginx"


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok
    print(("PASS  " if cond else "FAIL  ") + name + (f"  {extra}" if extra else ""))
    ok = ok and cond


async def main() -> int:
    async with httpx.AsyncClient(timeout=30) as c:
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
            cid_a = None
            async with system_session() as db:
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
                async with system_session() as db:
                    await db.execute(text("DELETE FROM conversations WHERE id = :id"), {"id": cid_a})
                    await db.commit()
            else:
                check("跨租户 handoff 被拒", False, "demo 租户/用户不存在")

            # 不带租户上下文：查询接口只能返回空/404，不能变成全表
            no_tenant = create_access_token("p0-no-tenant", None, "customer")
            r5 = await c.get(f"{NGINX}/v1/tickets",
                             headers={"Authorization": f"Bearer {no_tenant}"})
            body = r5.json() if r5.status_code == 200 else {}
            check("无租户上下文返回空/404", r5.status_code in (404, 200) and
                  (r5.status_code == 404 or body.get("items") == []),
                  f"status={r5.status_code}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
