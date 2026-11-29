import fakeredis.aioredis
import pytest

from services.agent import runtime


@pytest.mark.asyncio
async def test_token_budget_triggers_handoff(monkeypatch):
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(runtime, "redis_client", lambda: fake)
    monkeypatch.setattr(runtime, "CONV_TOKEN_CAP", 100)
    await runtime._charge_tokens("c1", {"prompt_tokens": 50, "completion_tokens": 10})
    with pytest.raises(runtime.BudgetExceeded):
        await runtime._charge_tokens("c1", {"prompt_tokens": 50, "completion_tokens": 10})


@pytest.mark.asyncio
async def test_token_budget_independent_per_conversation(monkeypatch):
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(runtime, "redis_client", lambda: fake)
    monkeypatch.setattr(runtime, "CONV_TOKEN_CAP", 100)
    for _ in range(5):
        await runtime._charge_tokens("c2", {"prompt_tokens": 10, "completion_tokens": 0})
    await runtime._charge_tokens("c3", {"prompt_tokens": 90, "completion_tokens": 0})
