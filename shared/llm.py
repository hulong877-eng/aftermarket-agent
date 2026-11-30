"""DeepSeek Chat Completions 客户端：并发限制、重试退避、备用模型。"""
from __future__ import annotations

import asyncio
import os

import httpx

from shared.circuit import CircuitOpen, llm_breaker


class LLMError(RuntimeError):
    pass


_sem = asyncio.Semaphore(int(os.environ.get("LLM_MAX_CONCURRENCY", "8")))
RETRY_STATUS = {429, 500, 502, 503, 504}


async def _post(payload: dict, key: str, base: str, model: str) -> httpx.Response:
    body = {**payload, "model": model}
    async with httpx.AsyncClient(timeout=90) as c:
        return await c.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json=body,
        )


async def _guarded_post(payload: dict, key: str, base: str, model: str) -> httpx.Response:
    try:
        return await llm_breaker.call(
            _post, payload, key, base, model,
            failure_check=lambda r: r.status_code in RETRY_STATUS,
        )
    except CircuitOpen as e:
        raise LLMError(str(e)) from e


async def chat(
    messages: list[dict],
    tools: list[dict] | None = None,
    temperature: float = 0.2,
    max_tokens: int = 700,
) -> dict:
    key = os.environ.get("DEEPSEEK_API_KEY", "")
    if os.environ.get("LLM_MOCK", "0") == "1" or not key:
        # 演示/测试模式：不调用真实模型，按关键词触发确定性工具调用
        import json as _json
        import re as _re
        import uuid as _uuid

        last_user = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if tool_msgs:
            joined = " | ".join(m.get("content", "") for m in tool_msgs)[:400]
            return {"content": f"（演示模式）查询结果：{joined}",
                    "tool_calls": [], "usage": {"prompt_tokens": 0, "completion_tokens": 0}}

        order = _re.search(r"[A-Z]\d{3,}", last_user)
        calls: list[tuple[str, dict]] = []
        if order and any(k in last_user for k in ("物流", "快递", "签收", "到哪")):
            calls.append(("get_shipment", {"order_no": order.group(0)}))
        elif order:
            calls.append(("get_order", {"order_no": order.group(0)}))
        if any(k in last_user for k in ("政策", "退款", "运费", "保修", "七天")):
            calls.append(("search_policy", {"query": last_user[:40]}))
        if calls:
            return {
                "content": "",
                "tool_calls": [{
                    "id": f"mock-{_uuid.uuid4().hex[:8]}", "type": "function",
                    "function": {"name": name,
                                 "arguments": _json.dumps(args, ensure_ascii=False)},
                } for name, args in calls],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0},
            }
        return {"content": "（演示模式）当前未配置模型，可查询政策、订单与物流；退款请提供订单号。",
                "tool_calls": [], "usage": {"prompt_tokens": 0, "completion_tokens": 0}}
    base = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
    model = os.environ.get("MODEL_CHAT", "deepseek-chat")
    fallback = os.environ.get("MODEL_FALLBACK", "")
    payload: dict = {
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    last_error = ""
    for attempt in range(3):
        try:
            async with asyncio.timeout(20):
                async with _sem:
                    r = await _guarded_post(payload, key, base, model)
        except TimeoutError as e:
            raise LLMError("模型并发已满，请稍后重试") from e
        except httpx.HTTPError as e:
            last_error = str(e)
            await asyncio.sleep(0.5 * (2 ** attempt))
            continue

        if r.status_code in RETRY_STATUS:
            last_error = f"{r.status_code}: {r.text[:120]}"
            await asyncio.sleep(0.5 * (2 ** attempt))
            continue
        if r.status_code >= 400:
            raise LLMError(f"LLM {r.status_code}: {r.text[:200]}")

        data = r.json()
        msg = data["choices"][0]["message"]
        return {
            "content": msg.get("content") or "",
            "tool_calls": msg.get("tool_calls") or [],
            "usage": data.get("usage", {}),
            "model": data.get("model", model),
        }

    # 备用模型兜底（只试一次）
    if fallback and fallback != model:
        try:
            r = await _guarded_post(payload, key, base, fallback)
            if r.status_code < 400:
                data = r.json()
                msg = data["choices"][0]["message"]
                return {
                    "content": msg.get("content") or "",
                    "tool_calls": msg.get("tool_calls") or [],
                    "usage": data.get("usage", {}),
                    "model": fallback,
                }
        except httpx.HTTPError:
            pass

    raise LLMError(f"模型调用失败（已重试 3 次）：{last_error}")
