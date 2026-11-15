"""Slice 2: failover across providers in order; all down -> 503."""
from fastapi.testclient import TestClient

from core.errors import ProviderError
from core.failover import route
from main import create_app
from tests.conftest import BODY, HEADERS, FakeProvider


def boom(name):
    return ProviderError(name, "server_error", status=500)


async def test_first_ok_second_never_called():
    p1, p2 = FakeProvider("p1", ["a"]), FakeProvider("p2", ["b"])
    res = await route([p1, p2], BODY)
    assert res.provider == "p1"
    assert p2.calls == 0
    assert [a.outcome for a in res.attempts] == ["ok"]


async def test_fails_over_to_next_provider():
    p1 = FakeProvider("p1", [boom("p1")] * 5)
    p2 = FakeProvider("p2", ["b"])
    res = await route([p1, p2], BODY, retries=0)
    assert res.provider == "p2"
    assert res.failovers == 1
    assert [(a.provider, a.outcome) for a in res.attempts] == [
        ("p1", "server_error"), ("p2", "ok")]


async def test_unexpected_exception_also_fails_over():
    p1 = FakeProvider("p1", [RuntimeError("bug")])
    p2 = FakeProvider("p2", ["b"])
    res = await route([p1, p2], BODY, retries=0)
    assert res.provider == "p2"


async def test_all_down_returns_no_provider():
    res = await route([FakeProvider("p1", [boom("p1")] * 5),
                       FakeProvider("p2", [boom("p2")] * 5)], BODY, retries=0)
    assert res.provider is None
    assert res.response is None


def test_endpoint_x_served_by_changes_on_failover(settings):
    p1 = FakeProvider("p1", [boom("p1")] * 5)
    app = create_app(settings, providers=[p1, FakeProvider("p2", ["b"])])
    r = TestClient(app).post("/v1/chat/completions", json=BODY, headers=HEADERS)
    assert r.status_code == 200
    assert r.headers["x-served-by"] == "p2"


def test_endpoint_all_down_is_clear_503(settings):
    app = create_app(settings, providers=[FakeProvider("p1", [boom("p1")] * 5)])
    r = TestClient(app).post("/v1/chat/completions", json=BODY, headers=HEADERS)
    assert r.status_code == 503
    err = r.json()["error"]
    assert err["type"] == "all_providers_down"
    assert err["attempts"][0]["provider"] == "p1"


def test_endpoint_no_providers_is_503_not_500(settings):
    r = TestClient(create_app(settings, providers=[])).post(
        "/v1/chat/completions", json=BODY, headers=HEADERS)
    assert r.status_code == 503
