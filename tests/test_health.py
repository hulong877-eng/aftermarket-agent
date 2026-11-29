from fastapi.testclient import TestClient

from shared.app_factory import create_app


def test_healthz():
    client = TestClient(create_app("all"))
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_metrics_exposed():
    client = TestClient(create_app("gateway"))
    client.get("/healthz")
    r = client.get("/metrics")
    assert r.status_code == 200
    assert "http_requests_total" in r.text


def test_request_id_header():
    client = TestClient(create_app("order"))
    r = client.get("/healthz")
    assert r.headers.get("x-request-id")
