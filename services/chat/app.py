"""chat：会话、消息、SSE、转人工（接管/回复/交回）。"""
from __future__ import annotations

import asyncio
import json
import os

import httpx
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from prometheus_client import Gauge
from pydantic import BaseModel, Field

from shared.auth import Principal, require_principal
from shared.circuit import CircuitOpen, agent_breaker
from shared.config import get_settings
from shared.db import session_factory
from shared.errors import AppError, Code
from shared.limits import check

from .store import (
    add_message,
    create_conversation,
    get_conversation,
    handoff_queue,
    list_messages,
    set_mode,
)

router = APIRouter(tags=["chat"])
AGENT_URL = os.environ.get("AGENT_URL", "http://agent:8000")
INTERNAL_TOKEN = get_settings().internal_token
STAFF = {"agent", "supervisor", "admin"}
SSE_CONNECTIONS = Gauge("sse_connections", "SSE 连接数", ["service"])


class SendIn(BaseModel):
    conversation_id: str | None = None
    text: str = Field(min_length=1, max_length=2000)


class AgentReplyIn(BaseModel):
    conversation_id: str
    text: str = Field(min_length=1, max_length=2000)


def _sse(event: str, data: dict, seq: int | None = None) -> str:
    lines = []
    if seq is not None:
        lines.append(f"id: {seq}")
    lines.append(f"event: {event}")
    lines.append(f"data: {json.dumps(data, ensure_ascii=False)}")
    return "\n".join(lines) + "\n\n"


def _staff(p: Principal) -> Principal:
    if p.role not in STAFF:
        raise AppError(Code.FORBIDDEN, "需要客服或管理员角色")
    return p


async def _agent_state(cid: str, tenant_id: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            r = await c.get(f"{AGENT_URL}/v1/agent/state/{cid}",
                            headers={"X-Internal-Token": INTERNAL_TOKEN,
                                     "X-Tenant-Id": tenant_id})
        return r.json() if r.status_code == 200 else {}
    except httpx.HTTPError:
        return {}


async def _agent_post(payload: dict) -> httpx.Response:
    async with httpx.AsyncClient(timeout=90) as c:
        return await c.post(
            f"{AGENT_URL}/v1/agent/run",
            json=payload,
            headers={"X-Internal-Token": INTERNAL_TOKEN},
        )


@router.post("/v1/chat/messages", status_code=201)
async def send_message(body: SendIn, p: Principal = Depends(require_principal)):
    # 限流用短会话；不要在整个 agent 调用（最长 90s）期间占着连接池
    async with session_factory()() as db:
        await check(db, p.tenant_id, "chat.send", per_minute=30,
                    user_id=p.user_id, per_user_per_minute=20)
    cid = body.conversation_id
    if cid:
        conv = await get_conversation(cid, p.tenant_id)
        if conv is None:
            raise AppError(Code.NOT_FOUND, "会话不存在")
    else:
        cid = await create_conversation(p.tenant_id, p.user_id, body.text[:20])
        conv = await get_conversation(cid, p.tenant_id)

    saved = await add_message(p.tenant_id, cid, "user", body.text, "user")

    if conv and conv["mode"] == "human":
        return {"conversation_id": cid, "message_id": saved["message_id"], "seq": saved["seq"],
                "answer": "", "mode": "human",
                "stream_url": f"/v1/chat/stream/{cid}?after={saved['seq']}"}

    try:
        payload = {"conversation_id": cid, "tenant_id": p.tenant_id, "user_id": p.user_id,
                   "text": body.text}
        r = await agent_breaker.call(
            _agent_post, payload,
            failure_check=lambda resp: resp.status_code >= 500,
        )
        if r.status_code >= 400:
            raise AppError(Code.UPSTREAM_UNAVAILABLE, f"agent 错误 {r.status_code}: {r.text[:200]}")
        result = r.json()
    except CircuitOpen as e:
        raise AppError(Code.UPSTREAM_UNAVAILABLE, "agent 熔断中") from e
    except httpx.HTTPError as e:
        raise AppError(Code.UPSTREAM_UNAVAILABLE, f"agent 不可用: {e}") from e

    answer = result.get("answer", "")
    saved = await add_message(p.tenant_id, cid, "assistant", answer, "bot")
    return {
        "conversation_id": cid,
        "message_id": saved["message_id"],
        "seq": saved["seq"],
        "answer": answer,
        "mode": "bot",
        "state": result.get("state_value"),
        "intent": result.get("intent"),
        "stream_url": f"/v1/chat/stream/{cid}?after={saved['seq'] - 1}",
    }


@router.get("/v1/chat/{conversation_id}/messages")
async def messages(
    conversation_id: str,
    after: int = Query(default=0),
    limit: int = Query(default=50, le=200),
    p: Principal = Depends(require_principal),
):
    if await get_conversation(conversation_id, p.tenant_id) is None:
        raise AppError(Code.NOT_FOUND, "会话不存在")
    rows = await list_messages(p.tenant_id, conversation_id, after, limit)
    return {"items": rows}


@router.get("/v1/chat/stream/{conversation_id}")
async def stream(
    conversation_id: str,
    after: int = Query(default=0),
    p: Principal = Depends(require_principal),
):
    if await get_conversation(conversation_id, p.tenant_id) is None:
        raise AppError(Code.NOT_FOUND, "会话不存在")

    async def gen():
        SSE_CONNECTIONS.labels("chat").inc()
        try:
            yield ": ping\n\n"
            yield _sse("stage", {"stage": "compose"})
            rows = await list_messages(p.tenant_id, conversation_id, after, 20)
            for m in rows:
                if m["role"] not in ("assistant", "system"):
                    continue
                text = m["content"]
                for i in range(0, len(text), 12):
                    yield _sse("token", {"text": text[i:i + 12]}, seq=m["id"])
                    await asyncio.sleep(0.02)
                yield _sse("done", {"message_id": str(m["id"]), "sender_type": m["sender_type"]},
                           seq=m["id"])
        finally:
            SSE_CONNECTIONS.labels("chat").dec()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- 转人工 ----------

@router.post("/v1/handoff/{conversation_id}/request")
async def request_handoff(conversation_id: str, p: Principal = Depends(require_principal)):
    conv = await get_conversation(conversation_id, p.tenant_id)
    if conv is None:
        raise AppError(Code.NOT_FOUND, "会话不存在")
    await set_mode(conversation_id, p.tenant_id, "human")
    await add_message(p.tenant_id, conversation_id, "system", "用户请求人工客服，已进入人工队列。", "system")
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            await c.post(f"{AGENT_URL}/v1/agent/handoff/{conversation_id}",
                         headers={"X-Internal-Token": INTERNAL_TOKEN,
                                  "X-Tenant-Id": p.tenant_id})
    except httpx.HTTPError:
        pass
    return {"conversation_id": conversation_id, "mode": "human"}


@router.get("/v1/handoff/queue")
async def queue(p: Principal = Depends(require_principal)):
    _staff(p)
    return {"items": await handoff_queue(p.tenant_id)}


@router.get("/v1/handoff/{conversation_id}")
async def handoff_detail(conversation_id: str, p: Principal = Depends(require_principal)):
    _staff(p)
    conv = await get_conversation(conversation_id, p.tenant_id)
    if conv is None:
        raise AppError(Code.NOT_FOUND, "会话不存在")
    msgs = await list_messages(p.tenant_id, conversation_id, 0, 20)
    state = await _agent_state(conversation_id, p.tenant_id)
    summary = f"会话 {conversation_id}：{len(msgs)} 条消息，状态 {state.get('state', 'IDLE')}；"
    summary += f"最近用户诉求：{msgs[-2]['content'][:40]}" if len(msgs) >= 2 else "暂无用户消息"
    return {"conversation": conv, "state": state, "messages": msgs, "summary": summary}


@router.post("/v1/handoff/{conversation_id}/claim")
async def claim(conversation_id: str, p: Principal = Depends(require_principal)):
    _staff(p)
    if await get_conversation(conversation_id, p.tenant_id) is None:
        raise AppError(Code.NOT_FOUND, "会话不存在")
    await set_mode(conversation_id, p.tenant_id, "human", p.user_id)
    await add_message(p.tenant_id, conversation_id, "system", "客服已接入，正在为您处理。", "system")
    return {"conversation_id": conversation_id, "mode": "human", "assigned_to": p.user_id}


@router.post("/v1/handoff/{conversation_id}/resume")
async def resume(conversation_id: str, p: Principal = Depends(require_principal)):
    _staff(p)
    if await get_conversation(conversation_id, p.tenant_id) is None:
        raise AppError(Code.NOT_FOUND, "会话不存在")
    await set_mode(conversation_id, p.tenant_id, "bot")
    await add_message(p.tenant_id, conversation_id, "system", "已交回智能助手，继续为您服务。", "system")
    return {"conversation_id": conversation_id, "mode": "bot"}


@router.post("/v1/chat/agent-reply", status_code=201)
async def agent_reply(body: AgentReplyIn, p: Principal = Depends(require_principal)):
    _staff(p)
    conv = await get_conversation(body.conversation_id, p.tenant_id)
    if conv is None:
        raise AppError(Code.NOT_FOUND, "会话不存在")
    if conv["mode"] != "human":
        raise AppError(Code.STATE_CONFLICT, "该会话不在人工模式")
    saved = await add_message(p.tenant_id, body.conversation_id, "assistant", body.text, "agent")
    return {"conversation_id": body.conversation_id, **saved}
