"""数据库连接：owner 系统引擎 + app_rw 租户引擎。

- session_factory()/system_session()：owner，系统级跨租户操作（迁移、seed、worker、reaper、publisher）。
- tenant_session(tid)/get_session()：app_rw，HTTP 请求路径；没有租户也走 rw，忘记带租户只会返回 0 行。
"""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from .config import get_settings
from .tenant import current_tenant

log = logging.getLogger(__name__)

_owner_engine: AsyncEngine | None = None
_owner_factory: async_sessionmaker[AsyncSession] | None = None
_rw_engine: AsyncEngine | None = None
_rw_factory: async_sessionmaker[AsyncSession] | None = None


def engine() -> AsyncEngine:
    global _owner_engine
    if _owner_engine is None:
        _owner_engine = create_async_engine(
            get_settings().database_url,
            pool_size=5,
            max_overflow=5,
            pool_pre_ping=True,
            pool_recycle=1800,
        )
    return _owner_engine


def rw_engine() -> AsyncEngine:
    global _rw_engine
    if _rw_engine is None:
        settings = get_settings()
        url = settings.database_rw_url or settings.database_url
        if not settings.database_rw_url:
            log.warning("DATABASE_RW_URL 未设置，tenant_session 回退 owner：RLS 不生效")
            if settings.require_rw_url:
                raise RuntimeError("DATABASE_RW_URL 未设置，RLS 不生效，拒绝启动")
        _rw_engine = create_async_engine(
            url,
            pool_size=5,
            max_overflow=5,
            pool_pre_ping=True,
            pool_recycle=1800,
        )
    return _rw_engine


def session_factory() -> async_sessionmaker[AsyncSession]:
    global _owner_factory
    if _owner_factory is None:
        _owner_factory = async_sessionmaker(engine(), expire_on_commit=False)
    return _owner_factory


def rw_session_factory() -> async_sessionmaker[AsyncSession]:
    global _rw_factory
    if _rw_factory is None:
        _rw_factory = async_sessionmaker(rw_engine(), expire_on_commit=False)
    return _rw_factory


@asynccontextmanager
async def system_session() -> AsyncIterator[AsyncSession]:
    """系统级会话：owner 引擎，允许跨租户；只给 worker/reaper/publisher/seed 用。"""
    async with session_factory()() as s:
        yield s


@asynccontextmanager
async def tenant_session(tenant_id: str | None) -> AsyncIterator[AsyncSession]:
    """请求级会话：强制 app_rw，并写入 app.tenant_id；无租户写空，RLS 返回 0 行。"""
    async with rw_session_factory()() as s:
        await s.execute(
            text("SELECT set_config('app.tenant_id', :t, false)"),
            {"t": tenant_id or ""},
        )
        try:
            yield s
        finally:
            try:
                await s.rollback()
                await s.execute(text("SELECT set_config('app.tenant_id', '', false)"))
            except Exception:  # noqa: BLE001 - 连接归还失败不应掩盖业务异常
                pass


async def get_session() -> AsyncIterator[AsyncSession]:
    async with tenant_session(current_tenant.get()) as s:
        yield s
