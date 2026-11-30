"""运行时 RLS：两个租户全部走 HTTP，并用 owner 直连确认数据真实存在。

第 5 条反向实验：把 app 的 DATABASE_RW_URL 指回 owner 后，第 2/3 条必须失败。
"""
from __future__ import annotations

import os
import subprocess
import uuid

import httpx
import pytest

BASE = os.environ.get("E2E_BASE", "")
ADMIN = os.environ.get("E2E_ADMIN", "http://127.0.0.1:18001")
pytestmark = pytest.mark.skipif(not BASE, reason="需要 E2E_BASE，且栈已启动")


def _register(c: httpx.Client, tag: str) -> dict:
    r = c.post(f"{BASE}/v1/auth/register", json={
        "email": f"rls-{tag}-{uuid.uuid4().hex[:8]}@example.com",
        "password": "rls-runtime-12345",
        "tenant_name": f"rls-{tag}",
    })
    assert r.status_code == 201, r.text
    data = r.json()
    data["headers"] = {"Authorization": f"Bearer {data['access_token']}"}
    return data


def _docker() -> list[str]:
    if os.name == "nt":
        return ["wsl", "-d", "Ubuntu", "-u", "root", "--", "docker"]
    return ["docker"]


def _owner_query(ticket_id: str) -> str:
    """用 owner 直连 Postgres，证明这张工单确实存在；仅测试用，不是运行时路径。"""
    docker = _docker()
    names = subprocess.run([*docker, "ps", "--format", "{{.Names}}"],
                           capture_output=True, text=True, check=True).stdout.splitlines()
    container = next((n for n in names if n.endswith("-postgres-1")), None)
    assert container, "找不到 postgres 容器"
    out = subprocess.run(
        [*docker, "exec", container, "psql", "-U", "app", "-d", "aftermarket",
         "-tAc", f"SELECT tenant_id::text FROM tickets WHERE id='{ticket_id}'"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return out


def test_runtime_rls_cross_tenant_ticket():
    with httpx.Client(timeout=30) as c:
        a = _register(c, "a")
        b = _register(c, "b")

        order = c.post(f"{ADMIN}/admin/orders", headers=a["headers"],
                       json={"amount": 59.0, "status": "PAID"})
        assert order.status_code == 201, order.text
        order_no = order.json()["order_no"]

        ticket = c.post(f"{BASE}/v1/tickets",
                        headers={**a["headers"], "Idempotency-Key": f"rls-{uuid.uuid4().hex}"},
                        json={"order_no": order_no, "type": "refund", "reason": "rls runtime"})
        assert ticket.status_code == 201, ticket.text
        ticket_id = ticket.json()["ticket_id"]

        # A 自己能读；B 读同一条必须 404，而不是靠应用层过滤
        assert c.get(f"{BASE}/v1/tickets/{ticket_id}", headers=a["headers"]).status_code == 200
        leaked = c.get(f"{BASE}/v1/tickets/{ticket_id}", headers=b["headers"])
        assert leaked.status_code == 404, f"租户 B 读到了 A 的工单：{leaked.status_code}"

        listed = c.get(f"{BASE}/v1/tickets", headers=b["headers"],
                       params={"order_no": order_no})
        assert listed.status_code == 200
        assert listed.json()["items"] == [], "租户 B 通过列表读到了 A 的工单"

        assert _owner_query(ticket_id) == a["tenant_id"]
