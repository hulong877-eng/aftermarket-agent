"""回调设计：验签、时间窗、事件去重、乱序丢弃。

这些逻辑不依赖具体支付渠道，mock 支付只是调用方。
"""
from __future__ import annotations

import time

from shared.webhook import should_apply, sign, verify

SECRET = "test-payment-secret-0123456789"


def test_signature_ok():
    ts = str(int(time.time()))
    body = b'{"event_id":"e1","version":2}'
    assert verify(SECRET, ts, body, sign(SECRET, ts, body))


def test_signature_bad_rejected():
    ts = str(int(time.time()))
    body = b'{"event_id":"e1"}'
    assert not verify(SECRET, ts, body, "deadbeef")


def test_expired_timestamp_rejected():
    old = str(int(time.time()) - 301)
    body = b"{}"
    assert not verify(SECRET, old, body, sign(SECRET, old, body), window=300)


def test_version_ordering():
    assert should_apply(2, 1)
    assert not should_apply(1, 1)
    assert not should_apply(1, 2)
