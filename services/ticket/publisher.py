"""outbox 投递器：轮询未发布事件，XADD 到 Redis Stream。"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging

import redis.asyncio as aioredis
from sqlalchemy import text

from shared.config import get_settings
from shared.db import session_factory

log = logging.getLogger("outbox")
STREAM = "stream:events"


async def run(stop: asyncio.Event) -> None:
    s = get_settings()
    r = aioredis.from_url(s.redis_url, decode_responses=True)
    try:
        while not stop.is_set():
            try:
                async with session_factory()() as db:
                    rows = (
                        await db.execute(
                            text(
                                "SELECT id, tenant_id, aggregate_id, event_type, payload "
                                "FROM outbox WHERE published_at IS NULL "
                                "ORDER BY id LIMIT 50 FOR UPDATE SKIP LOCKED"
                            )
                        )
                    ).mappings().all()
                    for row in rows:
                        await r.xadd(
                            STREAM,
                            {
                                "event_id": str(row["id"]),
                                "tenant_id": str(row["tenant_id"]),
                                "aggregate_id": str(row["aggregate_id"]),
                                "event_type": row["event_type"],
                                "payload": json.dumps(row["payload"], ensure_ascii=False),
                            },
                        )
                        await db.execute(
                            text("UPDATE outbox SET published_at = now() WHERE id = :id"),
                            {"id": row["id"]},
                        )
                    await db.commit()
                    if rows:
                        log.info("published %d events", len(rows))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("outbox publish failed")
            await asyncio.sleep(0.5)
    finally:
        await r.aclose()


@contextlib.asynccontextmanager
async def lifespan_task():
    stop = asyncio.Event()
    task = asyncio.create_task(run(stop))
    try:
        yield
    finally:
        stop.set()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
