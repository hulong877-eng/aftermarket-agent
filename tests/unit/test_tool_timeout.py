"""工具超时隔离：超时返回错误事实，不抛异常。"""
from __future__ import annotations

import asyncio

from services.agent import tools
from services.agent.tool_guard import TOOL_CONCURRENCY, TOOL_TIMEOUTS


def test_timeout_returns_error_fact(monkeypatch):
    monkeypatch.setenv("TOOL_TIMEOUT_SCALE", "0.0001")
    out = asyncio.run(tools.get_shipment("t1", "A1001"))
    assert out == {"error": "tool_timeout", "tool": "get_shipment"}


def test_timeout_table_covers_five_tools():
    assert set(TOOL_TIMEOUTS) == {
        "search_policy", "get_order", "get_shipment", "get_ticket_status", "create_ticket"}
    assert TOOL_CONCURRENCY == 4


def test_unknown_tool_keeps_return_shape():
    out = asyncio.run(tools.execute("nope", {}, "t1", "c1"))
    assert out["error"].startswith("未知工具")
