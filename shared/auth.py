"""认证：密码哈希、JWT 签发/校验、请求主体。"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import get_settings
from .errors import AppError, Code

_hasher = PasswordHasher()
_bearer = HTTPBearer(auto_error=False)


def hash_password(raw: str) -> str:
    return _hasher.hash(raw)


def verify_password(raw: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, raw)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


@dataclass(frozen=True)
class Principal:
    user_id: str
    tenant_id: str
    role: str
    scopes: tuple[str, ...] = field(default_factory=tuple)


def create_access_token(user_id: str, tenant_id: str, role: str) -> str:
    s = get_settings()
    now = int(time.time())
    payload = {
        "sub": user_id,
        "tid": tenant_id,
        "role": role,
        "iat": now,
        "exp": now + s.jwt_ttl_seconds,
        "typ": "access",
    }
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> dict:
    s = get_settings()
    try:
        return jwt.decode(token, s.jwt_secret, algorithms=["HS256"])
    except jwt.ExpiredSignatureError as e:
        raise AppError(Code.UNAUTHORIZED, "token 已过期") from e
    except jwt.PyJWTError as e:
        raise AppError(Code.UNAUTHORIZED, "token 无效") from e


async def require_principal(
    cred: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Principal:
    if cred is None or cred.scheme.lower() != "bearer":
        raise AppError(Code.UNAUTHORIZED, "缺少 Bearer token")
    claims = decode_token(cred.credentials)
    if claims.get("typ") != "access":
        raise AppError(Code.UNAUTHORIZED, "token 类型错误")
    return Principal(user_id=claims["sub"], tenant_id=claims["tid"], role=claims["role"])


def require_role(*roles: str):
    async def _dep(p: Principal = Depends(require_principal)) -> Principal:
        if roles and p.role not in roles:
            raise AppError(Code.FORBIDDEN, f"需要角色 {roles}")
        return p

    return _dep
