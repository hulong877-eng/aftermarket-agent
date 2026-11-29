"""数据库连接与请求级会话。

RLS_ENFORCE=1 时，带租户上下文的请求会 `SET ROLE app_rw` 并设置 `app.tenant_id`，
由数据库策略兜底；未设置上下文的请求（登录、注册）保持 owner 连接。
"""
from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from .config import get_settings
from .tenant import current_tenant

_engine: AsyncEngine | None = None
_factory: async_sessionmaker[AsyncSession] | None = None


def engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(
            get_settings().database_url,
            pool_size=5,
            max_overflow=5,
            pool_pre_ping=True,
            pool_recycle=1800,
        )
    return _engine


def session_factory() -> async_sessionmaker[AsyncSession]:
    global _factory
    if _factory is None:
        _factory = async_sessionmaker(engine(), expire_on_commit=False)
    return _factory


async def get_session() -> AsyncIterator[AsyncSession]:
    async with session_factory()() as s:
        tenant = current_tenant.get()
        if tenant:
            # ticket 以 app_rw 连接，策略始终生效；其他服务为 owner，此设置无害
            await s.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tenant})
        try:
            yield s
        finally:
            if tenant:
                try:
                    await s.rollback()
                    await s.execute(text("SELECT set_config('app.tenant_id', '', false)"))
                except Exception:  # noqa: BLE001 - 连接归还失败不应掩盖业务异常
                    pass
