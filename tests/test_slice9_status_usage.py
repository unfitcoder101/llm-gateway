"""Slice 9 backend support: /status tells the UI about usage, and CORS works for Vite."""
from fastapi.testclient import TestClient

from config import Settings
from main import create_app
from providers.mock import MockProvider
from tests.conftest import BODY, PUBLIC_HEADERS


def make(settings):
    app = create_app(settings, providers=[MockProvider("mock-a", latency_s=0)],
                     clock=lambda: 6_000_000.0)
    return TestClient(app)


def test_status_reports_usage_for_this_caller(settings):
    settings.rate_limit_per_min = 5
    settings.daily_cap = 100
    c = make(settings)
    u = c.get("/status").json()["usage"]
    assert u == {"requests_today": 0, "daily_cap": 100,
                 "rate_limit_per_min": 5, "rate_limit_left": 5}
    for i in range(2):
        c.post("/v1/chat/completions", json=BODY, headers={**PUBLIC_HEADERS, "x-request-id": str(i)})
    u = c.get("/status").json()["usage"]
    assert u["requests_today"] == 2 and u["rate_limit_left"] == 3


def test_polling_status_does_not_use_rate_limit(settings):
    settings.rate_limit_per_min = 2
    c = make(settings)
    for _ in range(10):
        c.get("/status")
    assert c.get("/status").json()["usage"]["rate_limit_left"] == 2


def test_rate_limit_left_never_negative(settings):
    settings.rate_limit_per_min = 1
    c = make(settings)
    for i in range(3):
        c.post("/v1/chat/completions", json=BODY, headers={**PUBLIC_HEADERS, "x-request-id": str(i)})
    assert c.get("/status").json()["usage"]["rate_limit_left"] == 0


def test_default_cors_allows_vite_dev_origin_and_exposes_x_served_by(settings):
    settings.allowed_origins = Settings().allowed_origins  # the shipped default
    assert "http://localhost:5173" in settings.allowed_origins
    c = make(settings)
    pre = c.options("/v1/chat/completions", headers={
        "origin": "http://localhost:5173", "access-control-request-method": "POST",
        "access-control-request-headers": "content-type,x-tenant,x-feature,x-request-id"})
    assert pre.status_code == 200
    assert pre.headers["access-control-allow-origin"] == "http://localhost:5173"
    r = c.post("/v1/chat/completions", json=BODY,
               headers={**PUBLIC_HEADERS, "origin": "http://localhost:5173"})
    exposed = r.headers["access-control-expose-headers"].lower()
    assert "x-served-by" in exposed and "x-request-id" in exposed and "retry-after" in exposed
