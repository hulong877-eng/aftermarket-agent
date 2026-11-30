"""agent 409：重试一次，仍冲突返回 409；其它错误仍是 503。"""
from __future__ import annotations

import httpx
import pytest

from services.chat import turn
from shared.errors import AppError, Code


def resp(code: int) -> httpx.Response:
    return httpx.Response(code, request=httpx.Request("POST", "http://agent"))


@pytest.fixture
def direct_breaker(monkeypatch):
    async def direct(fn, *args, failure_check=None, **kwargs):
        return await fn(*args, **kwargs)

    monkeypatch.setattr(turn.agent_breaker, "call", direct)


@pytest.mark.asyncio
async def test_409_then_200_retries_once(monkeypatch, direct_breaker):
    calls = 0

    async def fake_post(payload):
        nonlocal calls
        calls += 1
        return resp(409 if calls == 1 else 200)

    monkeypatch.setattr(turn, "_agent_post", fake_post)
    r = await turn._call_agent({"x": 1})
    assert r.status_code == 200
    assert calls == 2


@pytest.mark.asyncio
async def test_two_409_raises_state_conflict(monkeypatch, direct_breaker):
    async def fake_post(payload):
        return resp(409)

    monkeypatch.setattr(turn, "_agent_post", fake_post)
    with pytest.raises(AppError) as e:
        await turn._call_agent({"x": 1})
    assert e.value.code == Code.STATE_CONFLICT


@pytest.mark.asyncio
async def test_500_is_upstream_not_retried(monkeypatch, direct_breaker):
    calls = 0

    async def fake_post(payload):
        nonlocal calls
        calls += 1
        return resp(500)

    async def no_add(*args, **kwargs):
        raise AssertionError("500 不应写 assistant")

    monkeypatch.setattr(turn, "_agent_post", fake_post)
    monkeypatch.setattr(turn, "add_message", no_add)
    with pytest.raises(AppError) as e:
        await turn.run_turn("c1", "t1", "u1", "hi")
    assert e.value.code == Code.UPSTREAM_UNAVAILABLE
    assert calls == 1
