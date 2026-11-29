"""数据库连接与请求级会话。

租户上下文用会话级 `set_config('app.tenant_id', ..., false)`：
- 每次从连接池取出会话时先写入当前租户（没有租户则写空）；
- finally 再清一次，防止上下文泄漏到下一个请求；
- 即使 finally 清理失败，下一次 checkout 也会覆盖，正确性不依赖单次清理成功。

不用 `SET LOCAL` 的原因：一个请求内会多次 commit，`SET LOCAL` 在第一次 commit 后失效。
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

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


@asynccontextmanager
async def tenant_session(tenant_id: str | None) -> AsyncIterator[AsyncSession]:
    """带租户上下文的会话：取出连接先覆盖 GUC，归还前再清一次。"""
    async with session_factory()() as s:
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
