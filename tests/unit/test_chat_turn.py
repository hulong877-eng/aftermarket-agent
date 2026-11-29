"""run_turn 同步路径：调 agent + 写 assistant，返回结构不变。"""
from __future__ import annotations

import pytest

from services.chat import turn


class _Resp:
    status_code = 200

    def json(self):
        return {"answer": "回答", "state_value": "IDLE", "intent": "policy_qa"}


@pytest.mark.asyncio
async def test_run_turn_writes_assistant(monkeypatch):
    async def fake_post(payload):
        assert payload["text"] == "你好"
        return _Resp()

    async def fake_add(tenant_id, cid, role, content, sender_type):
        assert (tenant_id, cid, role, content, sender_type) == ("t1", "c1", "assistant", "回答", "bot")
        return {"seq": 7, "message_id": "m1"}

    monkeypatch.setattr(turn, "_agent_post", fake_post)
    monkeypatch.setattr(turn, "add_message", fake_add)
    out = await turn.run_turn("c1", "t1", "u1", "你好")
    assert out["answer"] == "回答"
    assert out["seq"] == 7
    assert out["stream_url"].endswith("after=6")
