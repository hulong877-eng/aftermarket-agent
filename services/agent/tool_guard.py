"""工具调用隔离：按工具超时 + 每工具并发信号量。

只包一层装饰器，工具函数本身与 execute() 的返回结构不变。
"""
from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from typing import Any

from shared.circuit import CircuitBreaker, CircuitOpen

TOOL_TIMEOUTS: dict[str, float] = {
    "search_policy": 3.0,
    "get_order": 2.0,
    "get_shipment": 2.0,
    "get_ticket_status": 1.5,
    "create_ticket": 3.0,
}
TOOL_CONCURRENCY = 4
_SEMS: dict[tuple[str, asyncio.AbstractEventLoop], asyncio.Semaphore] = {}


def _sem(name: str) -> asyncio.Semaphore:
    key = (name, asyncio.get_running_loop())
    sem = _SEMS.get(key)
    if sem is None:
        sem = asyncio.Semaphore(TOOL_CONCURRENCY)
        _SEMS[key] = sem
    return sem


def _timeout_scale() -> float:
    try:
        scale = float(os.environ.get("TOOL_TIMEOUT_SCALE", "1.0"))
    except ValueError:
        return 1.0
    return scale if scale > 0 else 1.0


def timeout_for(name: str) -> float:
    return TOOL_TIMEOUTS.get(name, 5.0) * _timeout_scale()


def guarded(name: str) -> Callable[[Callable[..., Awaitable[dict]]], Callable[..., Awaitable[dict]]]:
    """并发限制 + 超时；超时返回错误事实，不向上抛。"""

    def deco(fn: Callable[..., Awaitable[dict]]) -> Callable[..., Awaitable[dict]]:
        async def wrapper(*args: Any, **kwargs: Any) -> dict:
            sem = _sem(name)
            limit = timeout_for(name)
            try:
                await asyncio.wait_for(sem.acquire(), timeout=limit)
            except TimeoutError:
                return {"error": "tool_timeout", "tool": name}
            try:
                return await asyncio.wait_for(fn(*args, **kwargs), timeout=limit)
            except TimeoutError:
                return {"error": "tool_timeout", "tool": name}
            finally:
                sem.release()

        wrapper.__name__ = fn.__name__
        wrapper.__doc__ = fn.__doc__
        return wrapper

    return deco


def circuit_guarded(
    breaker: CircuitBreaker,
) -> Callable[[Callable[..., Awaitable[dict]]], Callable[..., Awaitable[dict]]]:
    """熔断打开时返回错误事实，让模型改口，不把 503 抛给用户。"""

    def deco(fn: Callable[..., Awaitable[dict]]) -> Callable[..., Awaitable[dict]]:
        async def wrapper(*args: Any, **kwargs: Any) -> dict:
            try:
                return await breaker.call(
                    fn, *args, failure_check=lambda r: bool(r.get("upstream")), **kwargs
                )
            except CircuitOpen:
                return {"error": "依赖熔断中", "tool": fn.__name__}

        wrapper.__name__ = fn.__name__
        wrapper.__doc__ = fn.__doc__
        return wrapper

    return deco
