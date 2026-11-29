"""熔断器状态机：OPEN / HALF_OPEN / CLOSED。"""
from __future__ import annotations

import asyncio

import pytest

from services.agent.tool_guard import circuit_guarded
from shared.circuit import CircuitBreaker, CircuitOpen


def make(clock, **kw):
    return CircuitBreaker("test", failure_threshold=5, window_seconds=60,
                          open_seconds=30, clock=clock, **kw)


async def ok():
    return "ok"


async def fail():
    raise RuntimeError("down")


@pytest.mark.asyncio
async def test_five_failures_open_and_short_circuit():
    t = [0.0]
    b = make(lambda: t[0])
    for _ in range(5):
        with pytest.raises(RuntimeError):
            await b.call(fail)
    assert b.state == "OPEN"
    with pytest.raises(CircuitOpen):
        await b.call(ok)


@pytest.mark.asyncio
async def test_open_to_half_open_success_closes():
    t = [0.0]
    b = make(lambda: t[0])
    for _ in range(5):
        with pytest.raises(RuntimeError):
            await b.call(fail)
    t[0] = 31
    assert await b.call(ok) == "ok"
    assert b.state == "CLOSED"


@pytest.mark.asyncio
async def test_half_open_failure_reopens():
    t = [0.0]
    b = make(lambda: t[0])
    for _ in range(5):
        with pytest.raises(RuntimeError):
            await b.call(fail)
    t[0] = 31
    with pytest.raises(RuntimeError):
        await b.call(fail)
    assert b.state == "OPEN"


@pytest.mark.asyncio
async def test_old_failures_outside_window_do_not_open():
    t = [0.0]
    b = make(lambda: t[0])
    for i in range(4):
        t[0] = i
        with pytest.raises(RuntimeError):
            await b.call(fail)
    t[0] = 200
    with pytest.raises(RuntimeError):
        await b.call(fail)
    assert b.state == "CLOSED"


@pytest.mark.asyncio
async def test_5xx_result_counts_as_failure():
    t = [0.0]
    b = make(lambda: t[0])

    async def resp(code):
        return {"status": code}

    for _ in range(5):
        await b.call(resp, 503, failure_check=lambda r: r["status"] >= 500)
    assert b.state == "OPEN"


@pytest.mark.asyncio
async def test_cancelled_probe_reopens_not_stuck():
    t = [0.0]
    b = make(lambda: t[0])
    for _ in range(5):
        with pytest.raises(RuntimeError):
            await b.call(fail)
    t[0] = 31

    async def slow():
        await asyncio.sleep(10)

    task = asyncio.create_task(b.call(slow))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert b.state == "OPEN"


@pytest.mark.asyncio
async def test_tool_5xx_marker_opens_breaker():
    t = [0.0]
    b = make(lambda: t[0])

    async def tool_5xx():
        return {"error": "订单服务错误 503", "upstream": True}

    guarded = circuit_guarded(b)(tool_5xx)
    for _ in range(5):
        await guarded()
    assert b.state == "OPEN"


@pytest.mark.asyncio
async def test_closed_external_cancel_does_not_open():
    t = [0.0]
    b = make(lambda: t[0])

    async def slow():
        await asyncio.sleep(10)

    task = asyncio.create_task(b.call(slow))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert b.state == "CLOSED"
