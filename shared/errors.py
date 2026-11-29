"""统一错误码与异常。HTTP 状态码映射见 FINAL_DESIGN §8。"""
from __future__ import annotations

from enum import IntEnum


class Code(IntEnum):
    INVALID_ARGUMENT = 40001
    UNAUTHORIZED = 40101
    REFRESH_REUSED = 40102
    FORBIDDEN = 40301
    NOT_FOUND = 40401
    IDEMPOTENCY_CONFLICT = 40901
    STATE_CONFLICT = 40902
    RATE_LIMITED = 42901
    INTERNAL = 50001
    UPSTREAM_UNAVAILABLE = 50301
    TIMEOUT = 50401


HTTP_STATUS = {
    Code.INVALID_ARGUMENT: 400,
    Code.UNAUTHORIZED: 401,
    Code.REFRESH_REUSED: 401,
    Code.FORBIDDEN: 403,
    Code.NOT_FOUND: 404,
    Code.IDEMPOTENCY_CONFLICT: 409,
    Code.STATE_CONFLICT: 409,
    Code.RATE_LIMITED: 429,
    Code.INTERNAL: 500,
    Code.UPSTREAM_UNAVAILABLE: 503,
    Code.TIMEOUT: 504,
}


class AppError(Exception):
    def __init__(self, code: Code, message: str = "", data: dict | None = None):
        self.code = code
        self.message = message or code.name
        self.data = data or {}
        super().__init__(f"[{int(code)}] {self.message}")

    @property
    def http_status(self) -> int:
        return HTTP_STATUS[self.code]
