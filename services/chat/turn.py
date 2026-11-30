"""同步/异步共用的单轮执行：调 agent、写 assistant 消息。"""
from __future__ import annotations

import os

import httpx

from shared.circuit import CircuitOpen, agent_breaker
from shared.config import get_settings
from shared.errors import AppError, Code

from .store import add_message

AGENT_URL = os.environ.get("AGENT_URL", "http://agent:8000")
INTERNAL_TOKEN = get_settings().internal_token


async def _agent_post(payload: dict) -> httpx.Response:
    async with httpx.AsyncClient(timeout=90) as c:
        return await c.post(
            f"{AGENT_URL}/v1/agent/run",
            json=payload,
            headers={"X-Internal-Token": INTERNAL_TOKEN},
        )


async def _call_agent(payload: dict, retries: int = 1) -> httpx.Response:
    """agent 409 表示会话状态被其他副本更新；重试一次，仍冲突返回 409。"""
    r = await agent_breaker.call(
        _agent_post, payload,
        failure_check=lambda resp: resp.status_code >= 500,
    )
    while r.status_code == 409 and retries > 0:
        retries -= 1
        r = await agent_breaker.call(
            _agent_post, payload,
            failure_check=lambda resp: resp.status_code >= 500,
        )
    if r.status_code == 409:
        raise AppError(Code.STATE_CONFLICT, "会话正忙，请重试")
    return r


async def run_turn(conversation_id: str, tenant_id: str, user_id: str, text: str) -> dict:
    payload = {"conversation_id": conversation_id, "tenant_id": tenant_id,
               "user_id": user_id, "text": text}
    try:
        r = await _call_agent(payload)
        if r.status_code >= 400:
            raise AppError(Code.UPSTREAM_UNAVAILABLE, f"agent 错误 {r.status_code}: {r.text[:200]}")
        result = r.json()
    except CircuitOpen as e:
        raise AppError(Code.UPSTREAM_UNAVAILABLE, "agent 熔断中") from e
    except httpx.HTTPError as e:
        raise AppError(Code.UPSTREAM_UNAVAILABLE, f"agent 不可用: {e}") from e

    answer = result.get("answer", "")
    saved = await add_message(tenant_id, conversation_id, "assistant", answer, "bot")
    return {
        "conversation_id": conversation_id,
        "message_id": saved["message_id"],
        "seq": saved["seq"],
        "answer": answer,
        "mode": "bot",
        "state": result.get("state_value"),
        "intent": result.get("intent"),
        "stream_url": f"/v1/chat/stream/{conversation_id}?after={saved['seq'] - 1}",
    }
