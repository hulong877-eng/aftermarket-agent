"""日志、请求上下文与指标。"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import uuid

from fastapi import FastAPI, Request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

REQUEST_ID = "x-request-id"

http_requests = Counter("http_requests_total", "HTTP 请求数", ["service", "route", "status"])
http_latency = Histogram("http_request_duration_seconds", "HTTP 延迟", ["service", "route"])


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        base = {
            "ts": round(record.created, 3),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key in ("request_id", "tenant_id", "trace_id", "route", "status"):
            if hasattr(record, key):
                base[key] = getattr(record, key)
        if "trace_id" not in base:
            base["trace_id"] = _current_trace_id()
        if record.exc_info:
            base["exc"] = self.formatException(record.exc_info)[:2000]
        return json.dumps(base, ensure_ascii=False)


def _current_trace_id() -> str:
    try:
        from opentelemetry import trace

        ctx = trace.get_current_span().get_span_context()
        return format(ctx.trace_id, "032x") if ctx.is_valid else ""
    except Exception:
        return ""


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())


class ContextMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, service: str):
        super().__init__(app)
        self.service = service

    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get(REQUEST_ID) or uuid.uuid4().hex[:16]
        request.state.request_id = request_id
        start = time.perf_counter()
        response = await call_next(request)
        elapsed = time.perf_counter() - start
        route = request.scope.get("route")
        route_path = getattr(route, "path", request.url.path)
        http_requests.labels(self.service, route_path, str(response.status_code)).inc()
        http_latency.labels(self.service, route_path).observe(elapsed)
        response.headers[REQUEST_ID] = request_id
        response.headers["X-Instance"] = os.environ.get("HOSTNAME", "unknown")
        trace_id = _current_trace_id()
        if trace_id:
            response.headers["X-Trace-Id"] = trace_id
        return response


def metrics_response() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


class SpanStatusMiddleware(BaseHTTPMiddleware):
    """把 HTTP 状态码写进 span，trace 里能直接看到 5xx。"""

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        try:
            from opentelemetry import trace

            span = trace.get_current_span()
            if span is not None and span.is_recording():
                span.set_attribute("http.status_code", response.status_code)
                if response.status_code >= 500:
                    span.set_attribute("error", True)
        except Exception:  # noqa: BLE001 - 观测失败不影响响应
            pass
        return response


def install(app: FastAPI, service: str) -> None:
    app.add_middleware(ContextMiddleware, service=service)
    app.add_api_route("/metrics", lambda: metrics_response(), methods=["GET"], include_in_schema=False)
    install_tracing(app, service)
    app.add_middleware(SpanStatusMiddleware)


def install_tracing(app: FastAPI, service: str) -> None:
    """OTel 埋点：FastAPI 入站 + httpx 出站，导出到 OTLP（Jaeger）。失败不影响业务。"""
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")
    if not endpoint:
        return
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({"service.name": service}))
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True))
        )
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(
            app, tracer_provider=provider, excluded_urls="/healthz,/metrics"
        )
        HTTPXClientInstrumentor().instrument(tracer_provider=provider)
        logging.getLogger(__name__).info("otel tracing enabled -> %s", endpoint)
    except Exception:
        logging.getLogger(__name__).exception("otel init failed, continue without tracing")
