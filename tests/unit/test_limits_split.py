"""限流细分：租户 / 用户 / IP 三层互不覆盖。"""
from __future__ import annotations

import fakeredis.aioredis
import pytest

from shared import limits
from shared.errors import AppError


class _Rows:
    def first(self):
        return None


class _DB:
    async def execute(self, *_args, **_kwargs):
        return _Rows()


@pytest.fixture
def fake(monkeypatch):
    r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(limits, "client", lambda: r)
    return r


@pytest.mark.asyncio
async def test_user_limit_21st_and_other_user_unaffected(fake):
    db = _DB()
    for _ in range(20):
        await limits.check(db, "t1", "chat.send", per_minute=30,
                           user_id="u1", per_user_per_minute=20)
    with pytest.raises(AppError) as e:
        await limits.check(db, "t1", "chat.send", per_minute=30,
                           user_id="u1", per_user_per_minute=20)
    assert e.value.data["scope"] == "user_rate"
    await limits.check(db, "t1", "chat.send", per_minute=30,
                       user_id="u2", per_user_per_minute=20)


@pytest.mark.asyncio
async def test_tenant_limit_31st(fake):
    db = _DB()
    for _ in range(30):
        await limits.check(db, "t1", "ticket.create", per_minute=30)
    with pytest.raises(AppError) as e:
        await limits.check(db, "t1", "ticket.create", per_minute=30)
    assert e.value.data["scope"] == "rate"


@pytest.mark.asyncio
async def test_ip_limit_11th(fake):
    for _ in range(10):
        await limits.check_ip("1.2.3.4", "auth.login", per_minute=10)
    with pytest.raises(AppError) as e:
        await limits.check_ip("1.2.3.4", "auth.login", per_minute=10)
    assert e.value.data["scope"] == "rate"


@pytest.mark.asyncio
async def test_legacy_call_without_user_unchanged(fake):
    db = _DB()
    await limits.check(db, "t1", "me", per_minute=120)
    await limits.check(db, "t1", "me", per_minute=120)


@pytest.mark.asyncio
async def test_same_idempotency_key_counts_once(fake):
    db = _DB()
    for _ in range(50):
        await limits.check(db, "t1", "ticket.create", per_minute=20,
                           user_id="u1", per_user_per_minute=10,
                           dedupe_key="same-key")
