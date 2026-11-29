"""第三方回调的最小工具：HMAC 验签、时间窗、版本乱序判断。"""
from __future__ import annotations

import hashlib
import hmac
import time

WINDOW_SECONDS = 300


def sign(secret: str, timestamp: str, body: bytes) -> str:
    msg = timestamp.encode() + b"." + body
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def verify(secret: str, timestamp: str | None, body: bytes, signature: str | None,
           now: float | None = None, window: int = WINDOW_SECONDS) -> bool:
    if not timestamp or not signature or not secret:
        return False
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    current = time.time() if now is None else now
    if abs(current - ts) > window:
        return False
    expected = sign(secret, timestamp, body)
    return hmac.compare_digest(expected, signature)


def should_apply(incoming_version: int, current_version: int) -> bool:
    """只接受严格更新的版本，重复/旧版本丢弃。"""
    return incoming_version > current_version
