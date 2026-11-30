"""按 APP_MODE 装配应用：all 模式挂全部路由，单服务模式只挂自己。"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from . import obs
from .auth import decode_token
from .config import Settings, get_settings
from .errors import AppError
from .tenant import current_tenant

log = logging.getLogger(__name__)


@asynccontextmanager
async def _grpc_lifespan(serve):
    stop = asyncio.Event()
    task = asyncio.create_task(serve(stop))
    try:
        yield
    finally:
        stop.set()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


MODE_SERVICES = {
    "gateway": ["gateway"],
    "chat": ["chat"],
    "agent": ["agent"],
    "ticket": ["ticket"],
    "order": ["order"],
    "knowledge": ["knowledge"],
    "all": ["gateway", "chat", "agent", "ticket", "order", "knowledge"],
}


def _routers(mode: str) -> list[tuple[str, object]]:
    """按模式懒加载：单服务镜像里只包含自己的代码，不能 import 其他服务。"""
    import importlib

    return [
        (name, importlib.import_module(f"services.{name}.app").router)
        for name in MODE_SERVICES[mode]
    ]


async def _check_db() -> bool:
    from .db import session_factory

    async with session_factory()() as db:
        await db.execute(text("SELECT 1"))
    return True


async def _check_redis() -> bool:
    from .limits import client

    return bool(await client().ping())


async def _ready_checks() -> dict[str, str]:
    checks = {"db": "ok", "redis": "ok"}
    for name, fn in (("db", _check_db), ("redis", _check_redis)):
        try:
            if not await asyncio.wait_for(fn(), timeout=1.0):
                checks[name] = "fail"
        except Exception:  # noqa: BLE001 - readiness 不把异常抛给探针
            checks[name] = "fail"
    return checks


def create_app(mode: str | None = None) -> FastAPI:
    settings: Settings = get_settings()
    mode = mode or settings.app_mode
    obs.setup_logging(settings.log_level)

    app = FastAPI(title="aftermarket-agent", version="0.1.0", docs_url="/docs")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        cms = []
        if mode in ("ticket", "all"):
            from services.ticket.publisher import lifespan_task

            cms.append(lifespan_task())
        if mode in ("knowledge", "all"):
            from services.knowledge.grpc_server import serve

            cms.append(_grpc_lifespan(serve))
        for cm in cms:
            await cm.__aenter__()
        if mode in ("knowledge", "all") and settings.knowledge_warm:
            try:
                from services.knowledge.embeddings import warm

                await asyncio.to_thread(warm)
            except Exception:  # noqa: BLE001 - 预热失败不阻塞启动
                log.exception("embedding warm 失败，检索将在首次请求时懒加载")
        try:
            yield
        finally:
            for cm in reversed(cms):
                await cm.__aexit__(None, None, None)

    app.router.lifespan_context = lifespan
    obs.install(app, service=mode)

    @app.middleware("http")
    async def _tenant_context(request: Request, call_next):
        """从 JWT 或内部头提取租户，供 RLS 会话使用。"""
        tenant = None
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            try:
                tenant = decode_token(auth[7:].strip()).get("tid")
            except Exception:  # noqa: BLE001 - 无效 token 交给路由层返回 401
                tenant = None
        if not tenant:
            internal = request.headers.get("x-internal-token", "")
            if internal and hmac.compare_digest(internal, settings.internal_token):
                tenant = request.headers.get("x-tenant-id") or None
        token = current_tenant.set(tenant)
        try:
            return await call_next(request)
        finally:
            current_tenant.reset(token)

    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        return JSONResponse(
            status_code=exc.http_status,
            content={
                "code": int(exc.code),
                "message": exc.message,
                "data": exc.data,
                "request_id": getattr(request.state, "request_id", ""),
            },
        )

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "service": mode}

    @app.get("/readyz")
    async def readyz():
        checks = await _ready_checks()
        ok = all(v == "ok" for v in checks.values())
        return JSONResponse(
            status_code=200 if ok else 503,
            content={"status": "ready" if ok else "not_ready", "checks": checks},
        )

    for _name, router in _routers(mode):
        app.include_router(router)

    return app
