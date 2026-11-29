"""进程内熔断器：CLOSED / OPEN / HALF_OPEN。

只做依赖隔离，不做重试；失败判定由调用方给出（异常或 5xx）。
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from prometheus_client import Counter, Gauge

from .errors import AppError, Code

log = logging.getLogger("circuit")
T = TypeVar("T")

CIRCUIT_STATE = Gauge("circuit_state", "熔断状态 0=closed 1=open 2=half_open", ["dep"])
CIRCUIT_SHORT = Counter("circuit_short_circuited_total", "被熔断短路次数", ["dep"])

CLOSED, OPEN, HALF_OPEN = 0, 1, 2


class CircuitOpen(AppError):
    def __init__(self, dep: str) -> None:
        super().__init__(Code.UPSTREAM_UNAVAILABLE, f"{dep} 依赖熔断中")


class CircuitBreaker:
    def __init__(
        self,
        dep: str,
        failure_threshold: int = 5,
        window_seconds: float = 60.0,
        open_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.dep = dep
        self.failure_threshold = failure_threshold
        self.window_seconds = window_seconds
        self.open_seconds = open_seconds
        self._clock = clock
        self._state = CLOSED
        self._failures: deque[float] = deque()
        self._opened_at = 0.0
        self._probe_in_flight = False
        self._lock = asyncio.Lock()
        CIRCUIT_STATE.labels(dep).set(CLOSED)

    @property
    def state(self) -> str:
        return ("CLOSED", "OPEN", "HALF_OPEN")[self._state]

    def _publish(self) -> None:
        CIRCUIT_STATE.labels(self.dep).set(self._state)

    async def _allow(self) -> None:
        async with self._lock:
            now = self._clock()
            if self._state == OPEN:
                if now - self._opened_at < self.open_seconds:
                    CIRCUIT_SHORT.labels(self.dep).inc()
                    log.warning("circuit short-circuited dep=%s state=OPEN", self.dep)
                    raise CircuitOpen(self.dep)
                self._state = HALF_OPEN
                self._probe_in_flight = False
                self._publish()
            if self._state == HALF_OPEN:
                if self._probe_in_flight:
                    CIRCUIT_SHORT.labels(self.dep).inc()
                    log.warning("circuit short-circuited dep=%s state=HALF_OPEN", self.dep)
                    raise CircuitOpen(self.dep)
                self._probe_in_flight = True

    async def _success(self) -> None:
        async with self._lock:
            if self._state == HALF_OPEN:
                self._state = CLOSED
                self._failures.clear()
                self._probe_in_flight = False
                self._publish()

    async def _failure(self) -> None:
        async with self._lock:
            now = self._clock()
            if self._state == HALF_OPEN:
                self._state = OPEN
                self._opened_at = now
                self._probe_in_flight = False
                self._publish()
                return
            if self._state == CLOSED:
                self._failures.append(now)
                while self._failures and now - self._failures[0] > self.window_seconds:
                    self._failures.popleft()
                if len(self._failures) >= self.failure_threshold:
                    self._state = OPEN
                    self._opened_at = now
                    self._publish()
                    log.warning("circuit opened dep=%s failures=%d", self.dep, len(self._failures))

    async def call(
        self,
        fn: Callable[..., Awaitable[T]],
        *args: Any,
        failure_check: Callable[[T], bool] | None = None,
        **kwargs: Any,
    ) -> T:
        await self._allow()
        try:
            result = await fn(*args, **kwargs)
        except CircuitOpen:
            raise
        except BaseException as e:
            # HALF_OPEN 探测被取消必须回 OPEN；CLOSED 下外部取消不计失败，避免部署重启误开熔断
            if self._state == HALF_OPEN or not isinstance(e, asyncio.CancelledError):
                await self._failure()
            raise
        if failure_check is not None and failure_check(result):
            await self._failure()
        else:
            await self._success()
        return result


llm_breaker = CircuitBreaker("llm")
order_breaker = CircuitBreaker("order")
agent_breaker = CircuitBreaker("agent")
knowledge_breaker = CircuitBreaker("knowledge")
