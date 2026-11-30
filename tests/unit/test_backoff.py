"""重投退避：2/4/8 封顶，时间戳间隔单调递增。"""
from __future__ import annotations

from worker.main import backoff_seconds, retry_at


def test_backoff_cap():
    assert [backoff_seconds(n) for n in (1, 2, 3, 4)] == [2.0, 4.0, 8.0, 8.0]


def test_retry_intervals_monotonic():
    now = 1000.0
    times = [retry_at(now, n) for n in (1, 2, 3)]
    gaps = [times[i + 1] - times[i] for i in range(2)]
    assert gaps == [2.0, 4.0]
    assert gaps[1] > gaps[0]
