"""同步/异步共用的单轮执行：进程内调 agent、写 assistant 消息。"""
from __future__ import annotations

from services.agent.runtime import run_turn as agent_run_turn
from shared.circuit import CircuitOpen, agent_breaker
from shared.errors import AppError, Code

from .store import add_message


async def _call_agent(payload: dict, retries: int = 1) -> dict:
    """agent 409 表示会话状态被其他副本更新；重试一次，仍冲突返回 409。"""
    async def call() -> dict:
        return await agent_run_turn(payload["tenant_id"], payload["conversation_id"], payload["text"])

    while True:
        try:
            return await agent_breaker.call(call)
        except AppError as e:
            if e.code == Code.STATE_CONFLICT and retries > 0:
                retries -= 1
                continue
            raise


async def run_turn(conversation_id: str, tenant_id: str, user_id: str, text: str) -> dict:
    payload = {"conversation_id": conversation_id, "tenant_id": tenant_id,
               "user_id": user_id, "text": text}
    try:
        result = await _call_agent(payload)
    except CircuitOpen as e:
        raise AppError(Code.UPSTREAM_UNAVAILABLE, "agent 熔断中") from e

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
