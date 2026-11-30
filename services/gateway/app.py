"""gateway：认证、刷新轮换、租户配额、认证审计。"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import secrets
import uuid

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from shared.audit import write_auth
from shared.auth import Principal, create_access_token, hash_password, require_principal, verify_password
from shared.config import get_settings
from shared.db import get_session
from shared.errors import AppError, Code
from shared.limits import check, check_ip

router = APIRouter(tags=["auth"])
log = logging.getLogger("gateway")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RT_TTL = 7 * 86400


class RegisterIn(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=128)
    tenant_name: str = Field(min_length=1, max_length=64)


class LoginIn(BaseModel):
    email: str
    password: str


class RefreshIn(BaseModel):
    refresh_token: str


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user_id: str
    tenant_id: str
    role: str


_redis: aioredis.Redis | None = None


def _r() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(get_settings().redis_url, decode_responses=True)
    return _redis


async def _issue(user_id: str, tenant_id: str, role: str) -> tuple[str, str]:
    access = create_access_token(user_id, tenant_id, role)
    jti = secrets.token_urlsafe(24)
    r = _r()
    await r.setex(f"rt:{jti}", RT_TTL, json.dumps({"u": user_id, "t": tenant_id, "r": role}))
    await r.sadd(f"user_rt:{user_id}", jti)
    await r.expire(f"user_rt:{user_id}", RT_TTL)
    return access, jti


async def _revoke_all(user_id: str) -> None:
    r = _r()
    for jti in await r.smembers(f"user_rt:{user_id}"):
        await r.delete(f"rt:{jti}", f"used:{jti}")
    await r.delete(f"user_rt:{user_id}")


async def _rotate(jti: str) -> dict:
    r = _r()
    val = await r.get(f"rt:{jti}")
    if val:
        await r.delete(f"rt:{jti}")
        await r.setex(f"used:{jti}", RT_TTL, val)
        return json.loads(val)
    used = await r.get(f"used:{jti}")
    if used:
        # 旧 token 被二次使用：吊销该用户全部会话
        await _revoke_all(json.loads(used)["u"])
        raise AppError(Code.REFRESH_REUSED, "refresh token 已被使用，已强制下线", {"action": "force_relogin"})
    raise AppError(Code.UNAUTHORIZED, "refresh token 无效")


def _is_local_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return addr.is_loopback or addr.is_private


def _client_ip(request: Request) -> str:
    return (request.headers.get("x-real-ip") or request.client.host if request.client else "") or ""


@router.post("/v1/auth/register", response_model=TokenOut, status_code=201)
async def register(body: RegisterIn, request: Request, db: AsyncSession = Depends(get_session)):
    if not EMAIL_RE.match(body.email):
        raise AppError(Code.INVALID_ARGUMENT, "邮箱格式不正确")
    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
    try:
        await db.execute(
            text("INSERT INTO tenants (id, name, plan) VALUES (:id, :name, 'basic')"),
            {"id": tenant_id, "name": body.tenant_name},
        )
        await db.execute(
            text("INSERT INTO users (id, tenant_id, email, role) VALUES (:id, :tid, :email, 'admin')"),
            {"id": user_id, "tid": tenant_id, "email": body.email.lower()},
        )
        await db.execute(
            text("INSERT INTO tenant_settings (tenant_id) VALUES (:tid) ON CONFLICT DO NOTHING"),
            {"tid": tenant_id},
        )
        await db.execute(
            text("INSERT INTO user_credentials (user_id, password_hash) VALUES (:uid, :h)"),
            {"uid": user_id, "h": hash_password(body.password)},
        )
        await write_auth(db, tenant_id, user_id, "register", _client_ip(request), request.headers.get("user-agent", ""))
        await db.commit()
    except IntegrityError as e:
        await db.rollback()
        raise AppError(Code.INVALID_ARGUMENT, "邮箱已注册") from e

    access, refresh = await _issue(user_id, tenant_id, "admin")
    return TokenOut(access_token=access, refresh_token=refresh,
                    expires_in=get_settings().jwt_ttl_seconds,
                    user_id=user_id, tenant_id=tenant_id, role="admin")


@router.post("/v1/auth/guest", response_model=TokenOut, status_code=201)
async def guest(request: Request, db: AsyncSession = Depends(get_session)):
    """游客体验：每个访客独立租户，预置 2 个订单，避免演示数据互相污染。"""
    ip = _client_ip(request)
    key = f"guest:{ip}"
    n = await _r().incr(key)
    if n == 1:
        await _r().expire(key, 3600)
    if n > int(os.environ.get("GUEST_PER_HOUR", "10")):
        raise AppError(Code.RATE_LIMITED, "游客体验过于频繁，请稍后再试")

    suffix = uuid.uuid4().hex[:8]
    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
    email = f"guest-{suffix}@guest.local"
    try:
        await db.execute(
            text("INSERT INTO tenants (id, name, plan) VALUES (:id, :name, 'basic')"),
            {"id": tenant_id, "name": f"guest-{suffix}"},
        )
        await db.execute(
            text("INSERT INTO users (id, tenant_id, email, role) VALUES (:id, :t, :e, 'customer')"),
            {"id": user_id, "t": tenant_id, "e": email},
        )
        await db.execute(
            text("INSERT INTO tenant_settings (tenant_id) VALUES (:t) ON CONFLICT DO NOTHING"),
            {"t": tenant_id},
        )
        await db.execute(
            text("INSERT INTO user_credentials (user_id, password_hash) VALUES (:u, :h)"),
            {"u": user_id, "h": hash_password(secrets.token_urlsafe(24))},
        )
        # 游客请求没有 JWT 租户；刚建好租户后必须把 GUC 切到新租户，否则 RLS 会拦 orders/shipments
        await db.execute(
            text("SELECT set_config('app.tenant_id', :t, false)"),
            {"t": tenant_id},
        )
        for no, status, amount in (("A1001", "DELIVERED", 150.0), ("A1003", "PAID", 59.9)):
            await db.execute(
                text("INSERT INTO orders (tenant_id, order_no, user_id, status, amount) "
                     "VALUES (:t, :no, :u, :s, :a)"),
                {"t": tenant_id, "no": no, "u": user_id, "s": status, "a": amount},
            )
        await db.execute(
            text("INSERT INTO shipments (tenant_id, order_no, carrier, tracking_no, status) "
                 "VALUES (:t, 'A1001', 'SF', :tr, 'DELIVERED')"),
            {"t": tenant_id, "tr": f"SF{suffix.upper()}"},
        )
        await write_auth(db, tenant_id, user_id, "guest", ip, request.headers.get("user-agent", ""))
        await db.commit()
    except IntegrityError as e:
        await db.rollback()
        raise AppError(Code.INTERNAL, "创建体验店铺失败") from e

    # 给游客租户灌入演示知识库，否则政策问答演示为空
    try:
        from pathlib import Path as _Path

        import httpx
        kb = _Path(__file__).resolve().parents[2] / "data" / "kb"
        svc = create_access_token("svc-guest", tenant_id, "service")
        async with httpx.AsyncClient(timeout=30) as c:
            await asyncio.gather(*[
                c.post(
                    "http://knowledge:8000/v1/knowledge/ingest",
                    json={"title": f.stem, "source": f.name,
                          "text": f.read_text(encoding="utf-8")},
                    headers={"Authorization": f"Bearer {svc}"},
                )
                for f in sorted(kb.glob("*.md"))
            ])
    except Exception as e:  # noqa: BLE001 - 知识库失败不应阻断游客登录
        log.warning("guest kb ingest failed: %s", e)
    access, refresh = await _issue(user_id, tenant_id, "customer")
    return TokenOut(access_token=access, refresh_token=refresh,
                    expires_in=get_settings().jwt_ttl_seconds,
                    user_id=user_id, tenant_id=tenant_id, role="customer")


@router.post("/v1/auth/login", response_model=TokenOut)
async def login(body: LoginIn, request: Request, db: AsyncSession = Depends(get_session)):
    await check_ip(_client_ip(request), "auth.login",
                    per_minute=int(os.environ.get("LOGIN_RATE_PER_MINUTE", "10")))
    row = (
        await db.execute(
            text(
                "SELECT u.id, u.tenant_id, u.role, c.password_hash "
                "FROM users u JOIN user_credentials c ON c.user_id = u.id "
                "WHERE u.email = :email"
            ),
            {"email": body.email.lower()},
        )
    ).mappings().first()
    if row is None or not verify_password(body.password, row["password_hash"]):
        await write_auth(db, None, None, "login_failed", _client_ip(request),
                         request.headers.get("user-agent", ""))
        await db.commit()
        raise AppError(Code.UNAUTHORIZED, "邮箱或密码错误")

    if row["role"] == "admin" and not _is_local_ip(_client_ip(request)):
        await write_auth(db, str(row["tenant_id"]), str(row["id"]), "login_denied",
                         _client_ip(request), request.headers.get("user-agent", ""))
        await db.commit()
        raise AppError(Code.FORBIDDEN, "管理员仅限本机登录")

    await write_auth(db, str(row["tenant_id"]), str(row["id"]), "login",
                     _client_ip(request), request.headers.get("user-agent", ""))
    await db.commit()
    access, refresh = await _issue(str(row["id"]), str(row["tenant_id"]), row["role"])
    return TokenOut(access_token=access, refresh_token=refresh,
                    expires_in=get_settings().jwt_ttl_seconds,
                    user_id=str(row["id"]), tenant_id=str(row["tenant_id"]), role=row["role"])


@router.post("/v1/auth/refresh", response_model=TokenOut)
async def refresh(body: RefreshIn, request: Request, db: AsyncSession = Depends(get_session)):
    claims = await _rotate(body.refresh_token)
    if claims["r"] == "admin" and not _is_local_ip(_client_ip(request)):
        raise AppError(Code.FORBIDDEN, "管理员仅限本机登录")
    access, new_refresh = await _issue(claims["u"], claims["t"], claims["r"])
    await write_auth(db, claims["t"], claims["u"], "refresh", _client_ip(request),
                     request.headers.get("user-agent", ""))
    await db.commit()
    return TokenOut(access_token=access, refresh_token=new_refresh,
                    expires_in=get_settings().jwt_ttl_seconds,
                    user_id=claims["u"], tenant_id=claims["t"], role=claims["r"])


@router.post("/v1/auth/logout")
async def logout(body: RefreshIn, p: Principal = Depends(require_principal),
                 db: AsyncSession = Depends(get_session)):
    r = _r()
    await r.delete(f"rt:{body.refresh_token}")
    await r.srem(f"user_rt:{p.user_id}", body.refresh_token)
    await write_auth(db, p.tenant_id, p.user_id, "logout")
    await db.commit()
    return {"status": "ok"}


@router.get("/v1/me")
async def me(p: Principal = Depends(require_principal), db: AsyncSession = Depends(get_session)):
    await check(db, p.tenant_id, "me", per_minute=120)
    return {"user_id": p.user_id, "tenant_id": p.tenant_id, "role": p.role}
