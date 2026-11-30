"""延迟队列去重：先 ZREM 抢到，再 XADD。"""
from __future__ import annotations

import json

import fakeredis.aioredis
import pytest

from worker.main import DELAYED, STREAM, requeue_due


def _fields(event_id: str) -> str:
    return json.dumps({"event_id": event_id, "tenant_id": "t", "aggregate_id": "a",
                       "event_type": "refund.requested", "payload": "{}"})


@pytest.mark.asyncio
async def test_requeue_moves_due_and_clears_zset():
    r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    p1, p2 = _fields("e1"), _fields("e2")
    await r.zadd(DELAYED, {p1: 0, p2: 0})
    assert await requeue_due(r) == 2
    assert await r.xlen(STREAM) == 2
    assert await r.zcard(DELAYED) == 0


@pytest.mark.asyncio
async def test_same_payload_twice_no_duplicate():
    r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    payload = _fields("e1")
    await r.zadd(DELAYED, {payload: 0})
    assert await requeue_due(r) == 1
    assert await requeue_due(r) == 0
    assert await r.xlen(STREAM) == 1


@pytest.mark.asyncio
async def test_invalid_json_is_dropped():
    r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    await r.zadd(DELAYED, {"not-json": 0})
    assert await requeue_due(r) == 0
    assert await r.zcard(DELAYED) == 0
    assert await r.xlen(STREAM) == 0
