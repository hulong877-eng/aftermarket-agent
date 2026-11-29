"""游客沙箱 E2E：独立租户、跨租户隔离、知识库可检索、角色正确。

需要栈已启动；未设置 E2E_BASE 时跳过。
"""
from __future__ import annotations

import os
import uuid

import httpx
import pytest

BASE = os.environ.get("E2E_BASE", "")
pytestmark = pytest.mark.skipif(not BASE, reason="需要 E2E_BASE，且栈已启动")


def _guest(c: httpx.Client) -> dict:
    r = c.post("/v1/auth/guest")
    assert r.status_code == 201, r.text
    data = r.json()
    data["headers"] = {"Authorization": f"Bearer {data['access_token']}"}
    return data


def test_guest_tenants_isolated_and_have_kb():
    with httpx.Client(base_url=BASE, timeout=60) as c:
        g1, g2 = _guest(c), _guest(c)
        assert g1["tenant_id"] != g2["tenant_id"], "两个游客拿到了同一个租户"

        me = c.get("/v1/me", headers=g1["headers"])
        assert me.status_code == 200
        assert me.json()["role"] == "customer"

        order = c.get("/v1/orders/A1001", headers=g1["headers"])
        assert order.status_code == 200, order.text

        chat = c.post("/v1/chat/messages", json={"text": "你好"}, headers=g1["headers"])
        assert chat.status_code == 201, chat.text
        cid = chat.json()["conversation_id"]

        leaked = c.get(f"/v1/chat/{cid}/messages", headers=g2["headers"])
        assert leaked.status_code == 404, f"游客 B 读到了 A 的会话：{leaked.status_code}"

        hits = c.post("/v1/knowledge/search",
                      json={"query": "七天无理由", "top_k": 3},
                      headers=g1["headers"])
        assert hits.status_code == 200, hits.text
        assert hits.json()["hits"], "游客知识库没有内容"

        approve = c.post(f"/v1/tickets/{uuid.uuid4()}/approve",
                         json={"decision": "approve", "note": "x"},
                         headers=g1["headers"])
        assert approve.status_code == 403, f"游客居然能审批：{approve.status_code}"
