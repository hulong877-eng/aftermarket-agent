"""agent 409：重试一次；直接函数调用不再有 HTTP 500。"""
from __future__ import annotations

import pytest

from services.chat import turn
from shared.errors import AppError, Code


@pytest.fixture
def direct_breaker(monkeypatch):
    async def direct(fn, *args, **kwargs):
        return await fn(*args, **kwargs)

    monkeypatch.setattr(turn.agent_breaker, "call", direct)


@pytest.mark.asyncio
async def test_409_then_ok_retries_once(monkeypatch, direct_breaker):
    calls = 0

    async def fake_run(tenant_id, conversation_id, text):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise AppError(Code.STATE_CONFLICT, "conflict")
        return {"answer": "ok"}

    monkeypatch.setattr(turn, "agent_run_turn", fake_run)
    result = await turn._call_agent({"tenant_id": "t", "conversation_id": "c", "text": "hi"})
    assert result["answer"] == "ok"
    assert calls == 2


@pytest.mark.asyncio
async def test_two_conflicts_raise_state_conflict(monkeypatch, direct_breaker):
    async def fake_run(*args):
        raise AppError(Code.STATE_CONFLICT, "conflict")

    monkeypatch.setattr(turn, "agent_run_turn", fake_run)
    with pytest.raises(AppError) as e:
        await turn._call_agent({"tenant_id": "t", "conversation_id": "c", "text": "hi"})
    assert e.value.code == Code.STATE_CONFLICT


@pytest.mark.asyncio
async def test_agent_error_not_retried(monkeypatch, direct_breaker):
    calls = 0

    async def fake_run(*args):
        nonlocal calls
        calls += 1
        raise AppError(Code.UPSTREAM_UNAVAILABLE, "llm down")

    async def no_add(*args, **kwargs):
        raise AssertionError("失败不应写 assistant")

    monkeypatch.setattr(turn, "agent_run_turn", fake_run)
    monkeypatch.setattr(turn, "add_message", no_add)
    with pytest.raises(AppError) as e:
        await turn.run_turn("c1", "t1", "u1", "hi")
    assert e.value.code == Code.UPSTREAM_UNAVAILABLE
    assert calls == 1
