"""优雅停机 drain：正常等完，超时 cancel，不泄漏异常。"""
from __future__ import annotations

import asyncio

import pytest

from worker.main import drain


@pytest.mark.asyncio
async def test_drain_waits_for_fast_tasks():
    async def fast():
        await asyncio.sleep(0.01)
        return "ok"

    tasks = [asyncio.create_task(fast()) for _ in range(3)]
    assert await drain(tasks, timeout=1.0) == 0
    assert all(t.done() and not t.cancelled() for t in tasks)


@pytest.mark.asyncio
async def test_drain_cancels_slow_task():
    async def slow():
        await asyncio.sleep(5)

    task = asyncio.create_task(slow())
    assert await drain([task], timeout=0.1) == 1
    assert task.cancelled()


@pytest.mark.asyncio
async def test_drain_swallows_task_exception():
    async def boom():
        raise RuntimeError("boom")

    task = asyncio.create_task(boom())
    assert await drain([task], timeout=1.0) == 0
