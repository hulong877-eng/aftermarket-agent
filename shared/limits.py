"""租户级限流与月配额（Redis）。"""
from __future__ import annotations

import time

import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .errors import AppError, Code

_client: aioredis.Redis | None = None


def client() -> aioredis.Redis:
    global _client
    if _client is None:
        _client = aioredis.from_url(get_settings().redis_url, decode_responses=True)
    return _client


async def check(db: AsyncSession, tenant_id: str, route: str,
                per_minute: int = 60, user_id: str | None = None,
                per_user_per_minute: int | None = None,
                dedupe_key: str | None = None) -> None:
    """滑动分钟限流 + 月配额；超限抛 429，带 retry_after。

    user_id/per_user_per_minute 可选；不传时行为与旧版完全一致。
    """
    r = client()
    if dedupe_key:
        # 同一个 Idempotency-Key 的并发重放只计一次，避免限流误伤幂等压测/重试
        fresh = await r.set(f"rl:dedupe:{tenant_id}:{route}:{dedupe_key}", "1", ex=120, nx=True)
        if not fresh:
            return
    minute = int(time.time() // 60)
    rl_key = f"rl:{tenant_id}:{route}:{minute}"
    used = await r.incr(rl_key)
    if used == 1:
        await r.expire(rl_key, 120)
    if used > per_minute:
        raise AppError(Code.RATE_LIMITED, "请求过于频繁", {"retry_after": 60, "scope": "rate"})

    if user_id and per_user_per_minute:
        u_key = f"rl:u:{user_id}:{route}:{minute}"
        u_used = await r.incr(u_key)
        if u_used == 1:
            await r.expire(u_key, 120)
        if u_used > per_user_per_minute:
            raise AppError(Code.RATE_LIMITED, "请求过于频繁",
                           {"retry_after": 60, "scope": "user_rate"})

    month = time.strftime("%Y%m")
    q_key = f"quota:{tenant_id}:{month}"
    calls = await r.incr(q_key)
    if calls == 1:
        await r.expire(q_key, 32 * 86400)
    row = (
        await db.execute(
            text("SELECT monthly_quota FROM tenant_settings WHERE tenant_id = :t"),
            {"t": tenant_id},
        )
    ).first()
    limit = int(row[0]) if row else 10000
    if calls > limit:
        raise AppError(Code.RATE_LIMITED, "本月调用配额已用完", {"retry_after": 3600, "scope": "quota"})


async def check_ip(ip: str, route: str, per_minute: int = 10) -> None:
    """按 IP 的独立限流；只用于登录等未认证入口。"""
    r = client()
    minute = int(time.time() // 60)
    key = f"rl:ip:{ip}:{route}:{minute}"
    used = await r.incr(key)
    if used == 1:
        await r.expire(key, 120)
    if used > per_minute:
        raise AppError(Code.RATE_LIMITED, "请求过于频繁", {"retry_after": 60, "scope": "rate"})
