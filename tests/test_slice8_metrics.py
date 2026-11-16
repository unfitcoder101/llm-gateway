"""Slice 8: Prometheus metrics from SPEC.md."""
from fastapi.testclient import TestClient

from core.errors import SERVER_ERROR, ProviderError
from main import create_app
from providers.mock import MockProvider
from tests.conftest import BODY, HEADERS, PUBLIC_HEADERS, FakeProvider


def sample(app, name, **labels):
    return app.state.metrics.registry.get_sample_value(name, labels) or 0.0


def setup(settings, providers):
    app = create_app(settings, providers=providers, clock=lambda: 6_000_000.0)
    return app, TestClient(app)


def post(c, headers=HEADERS):
    return c.post("/v1/chat/completions", json=BODY, headers=headers)


def test_success_counts_and_latency(settings):
    app, c = setup(settings, [MockProvider("mock-a", latency_s=0)])
    post(c)
    assert sample(app, "gateway_requests_total", status="200", served_by="mock-a") == 1
    assert sample(app, "gateway_request_duration_seconds_count", served_by="mock-a") == 1
    assert sample(app, "gateway_provider_attempts_total", provider="mock-a", outcome="ok") == 1
    assert sample(app, "gateway_failovers_total") == 0


def test_failover_and_attempt_outcomes(settings):
    p1 = FakeProvider("mock-1", [ProviderError("mock-1", SERVER_ERROR, 500)] * 2)
    app, c = setup(settings, [p1, MockProvider("mock-b", latency_s=0)])
    post(c)
    assert sample(app, "gateway_failovers_total") == 1
    assert sample(app, "gateway_provider_attempts_total",
                  provider="mock-1", outcome="server_error") == 2


def test_errors_and_rejections_are_counted(settings):
    settings.rate_limit_per_min = 1
    p1 = FakeProvider("mock-1", [ProviderError("mock-1", SERVER_ERROR, 500)] * 2)
    app, c = setup(settings, [p1])
    assert post(c).status_code == 503
    assert post(c).status_code == 429
    assert sample(app, "gateway_requests_total", status="503", served_by="none") == 1
    assert sample(app, "gateway_requests_total", status="429", served_by="none") == 1
    missing = {k: v for k, v in PUBLIC_HEADERS.items() if k != "x-tenant"}
    post(c, missing)
    assert sample(app, "gateway_requests_total", status="400", served_by="none") == 1


def test_breaker_state_gauge_on_scrape(settings):
    p1 = FakeProvider("mock-1", [ProviderError("mock-1", SERVER_ERROR, 500)] * 10)
    app, c = setup(settings, [p1, MockProvider("mock-b", latency_s=0)])
    text = c.get("/metrics").text
    assert 'gateway_breaker_state{provider="mock-1"} 0.0' in text
    for _ in range(3):
        post(c)
    text = c.get("/metrics").text
    assert 'gateway_breaker_state{provider="mock-1"} 2.0' in text
    assert 'gateway_breaker_state{provider="mock-b"} 0.0' in text


def test_metrics_endpoint_lists_every_spec_metric(settings):
    _, c = setup(settings, [MockProvider("mock-a", latency_s=0)])
    post(c)
    text = c.get("/metrics").text
    for name in ("gateway_request_duration_seconds_bucket", "gateway_requests_total",
                 "gateway_failovers_total", "gateway_breaker_state", "redis_fallback_total",
                 "redis_up", "gateway_provider_attempts_total"):
        assert name in text, name


def test_metrics_do_not_leak_tenant_or_request_ids(settings):
    _, c = setup(settings, [MockProvider("mock-a", latency_s=0)])
    post(c, {**HEADERS, "x-tenant": "acme-secret", "x-request-id": "rid-xyz"})
    text = c.get("/metrics").text
    assert "acme-secret" not in text and "rid-xyz" not in text
