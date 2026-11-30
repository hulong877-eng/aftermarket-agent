"""同轮只读工具并行：总耗时约等于最慢一个，顺序保持 tool_calls 原序。"""
from __future__ import annotations

import asyncio
import time

import pytest

from services.agent import runtime


def _tc(call_id: str, name: str) -> dict:
    return {"id": call_id, "type": "function",
            "function": {"name": name, "arguments": "{}"}}


@pytest.mark.asyncio
async def test_readonly_tools_run_parallel(monkeypatch):
    async def fake_execute(name, args, tenant_id, conversation_id):
        if name == "get_shipment":
            await asyncio.sleep(0.3)
        return {"name": name}

    monkeypatch.setattr(runtime.tools, "execute", fake_execute)
    calls = [_tc("a", "get_shipment"), _tc("b", "get_order")]
    t0 = time.perf_counter()
    out = await runtime._run_tool_calls(calls, "t1", "c1")
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.4, elapsed
    assert [x["tc"]["id"] for x in out] == ["a", "b"]


@pytest.mark.asyncio
async def test_create_ticket_runs_after_readonly(monkeypatch):
    order = []

    async def fake_execute(name, args, tenant_id, conversation_id):
        order.append(name)
        if name == "search_policy":
            await asyncio.sleep(0.1)
        return {"ok": True}

    monkeypatch.setattr(runtime.tools, "execute", fake_execute)
    calls = [_tc("a", "create_ticket"), _tc("b", "search_policy")]
    out = await runtime._run_tool_calls(calls, "t1", "c1")
    assert [x["tc"]["id"] for x in out] == ["a", "b"]
    assert order.index("create_ticket") > order.index("search_policy")
