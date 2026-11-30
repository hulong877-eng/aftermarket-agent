"""readiness 探针：依赖失败 503，liveness 不受依赖影响。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from shared import app_factory


def _client() -> TestClient:
    return TestClient(app_factory.create_app("gateway"))


def test_readyz_503_when_db_fails(monkeypatch):
    async def db_fail():
        return False

    async def redis_ok():
        return True

    monkeypatch.setattr(app_factory, "_check_db", db_fail)
    monkeypatch.setattr(app_factory, "_check_redis", redis_ok)
    r = _client().get("/readyz")
    assert r.status_code == 503
    assert r.json()["checks"] == {"db": "fail", "redis": "ok"}


def test_readyz_200_when_both_ok(monkeypatch):
    async def ok():
        return True

    monkeypatch.setattr(app_factory, "_check_db", ok)
    monkeypatch.setattr(app_factory, "_check_redis", ok)
    r = _client().get("/readyz")
    assert r.status_code == 200
    assert r.json()["status"] == "ready"


def test_healthz_ignores_db_failure(monkeypatch):
    async def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(app_factory, "_check_db", boom)
    r = _client().get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
