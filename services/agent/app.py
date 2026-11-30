"""agent 内部接口：供 chat 读取会话状态（状态归 agent 独占）。"""
from __future__ import annotations

import hmac
import logging
import os

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from shared.config import get_settings
from shared.errors import AppError, Code

from .runtime import load_state, run_turn, save_state

router = APIRouter(tags=["agent"])
log = logging.getLogger("agent")


class RunIn(BaseModel):
    conversation_id: str
    tenant_id: str
    user_id: str
    text: str


@router.get("/v1/agent/state/{conversation_id}")
async def get_state(
    conversation_id: str,
    x_internal_token: str = Header(alias="X-Internal-Token"),
    x_tenant_id: str = Header(alias="X-Tenant-Id"),
):
    if not hmac.compare_digest(x_internal_token, get_settings().internal_token):
        raise HTTPException(status_code=401, detail="invalid internal token")
    return await load_state(conversation_id, x_tenant_id)


@router.get("/v1/agent/whoami")
async def whoami(x_internal_token: str = Header(alias="X-Internal-Token")):
    if not hmac.compare_digest(x_internal_token, get_settings().internal_token):
        raise AppError(Code.UNAUTHORIZED, "内部令牌无效")
    return {"instance": os.environ.get("HOSTNAME", "unknown")}


@router.post("/v1/agent/run")
async def run(
    body: RunIn,
    x_internal_token: str = Header(alias="X-Internal-Token"),
):
    if not hmac.compare_digest(x_internal_token, get_settings().internal_token):
        raise AppError(Code.UNAUTHORIZED, "内部令牌无效")
    try:
        import time

        from .metrics import TURN_SECONDS

        t0 = time.perf_counter()
        result = await run_turn(body.tenant_id, body.conversation_id, body.text)
        TURN_SECONDS.labels(str(result.get("intent") or "unknown")).observe(time.perf_counter() - t0)
        return result
    except Exception as e:  # noqa: BLE001
        log.exception("agent turn failed")
        raise AppError(Code.UPSTREAM_UNAVAILABLE, f"agent 处理失败: {e}") from e


@router.post("/v1/agent/handoff/{conversation_id}")
async def mark_handoff(
    conversation_id: str,
    x_internal_token: str = Header(alias="X-Internal-Token"),
    x_tenant_id: str = Header(alias="X-Tenant-Id"),
):
    if not hmac.compare_digest(x_internal_token, get_settings().internal_token):
        raise HTTPException(status_code=401, detail="invalid internal token")
    await save_state(conversation_id, x_tenant_id, {
        "state": "HANDOFF", "intent": "handoff", "slots": {}, "pending": {},
        "clarify_count": 0,
    })
    return {"conversation_id": conversation_id, "state": "HANDOFF"}
