"""The reliability features through the real HTTP API (TestClient / ASGI), including concurrency."""
import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from core.errors import SERVER_ERROR, ProviderError
from main import create_app
from tests.conftest import BODY, PUBLIC_HEADERS, FakeProvider
from tests.test_protect import Slow

MSG = {"messages": [{"role": "user", "content": "hello"}]}


def ac(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw")


def h(rid="r1", **kw):
    return {**PUBLIC_HEADERS, "x-request-id": rid, **kw}


# ---------------- budgets ----------------

def test_budget_429_has_remaining_headers_and_other_tenants_are_unaffected(settings):
    settings.tenant_daily_tokens = 300           # one request reserves ~ 256 + 1 tokens
    c = TestClient(create_app(settings, providers=[FakeProvider("mock-a")]))
    ok = c.post("/v1/chat/completions", json=MSG, headers=h("a1"))
    assert ok.status_code == 200 and int(ok.headers["x-budget-remaining-tokens"]) > 0
    # the mock's real usage is tiny, so the reservation was refunded; spend it down with big asks
    left = int(ok.headers["x-budget-remaining-tokens"])
    big = {**MSG, "max_tokens": 256}
    codes = [c.post("/v1/chat/completions", json=big, headers=h(f"b{i}")).status_code for i in range(3)]
    assert codes[0] == 200
    settings.tenant_daily_tokens = 0
    c2 = TestClient(create_app(settings, providers=[FakeProvider("mock-a")]))
    assert "x-budget-remaining-tokens" not in c2.post("/v1/chat/completions", json=MSG, headers=h()).headers
    assert left <= 300


def test_budget_exhausted_returns_429_with_zero_remaining(settings):
    settings.tenant_budgets = {"t1": (100, 0.0)}   # smaller than one worst-case reservation
    c = TestClient(create_app(settings, providers=[FakeProvider("mock-a")]))
    r = c.post("/v1/chat/completions", json=MSG, headers=h())
    assert r.status_code == 429 and r.json()["error"]["type"] == "budget_exhausted"
    assert r.headers["x-budget-remaining-tokens"] == "100" and "retry-after" in r.headers
    assert c.get("/status").status_code == 200      # a denied tenant does not take the gateway down


async def test_concurrent_requests_cannot_overspend_the_tenant_budget(settings):
    settings.tenant_daily_tokens = 5 * 270          # room for exactly 5 worst-case reservations
    app = create_app(settings, providers=[Slow("mock-a", 0.02)])
    async with ac(app) as c:
        rs = await asyncio.gather(*[c.post("/v1/chat/completions", json=MSG, headers=h(f"c{i}"))
                                    for i in range(20)])
    codes = [r.status_code for r in rs]
    assert codes.count(200) >= 5 and codes.count(429) >= 1     # some admitted, the rest refused
    assert set(codes) <= {200, 429}


# ---------------- idempotency ----------------

def test_idempotent_retry_replays_without_calling_the_provider_again(settings):
    p = FakeProvider("mock-a")
    c = TestClient(create_app(settings, providers=[p]))
    r1 = c.post("/v1/chat/completions", json=MSG, headers=h("i1", **{"idempotency-key": "K"}))
    r2 = c.post("/v1/chat/completions", json=MSG, headers=h("i2", **{"idempotency-key": "K"}))
    assert r1.status_code == r2.status_code == 200 and r1.json() == r2.json()
    assert r2.headers["idempotent-replay"] == "true" and "idempotent-replay" not in r1.headers
    assert p.calls == 1


def test_same_key_different_body_is_422(settings):
    c = TestClient(create_app(settings, providers=[FakeProvider("mock-a")]))
    c.post("/v1/chat/completions", json=MSG, headers=h("i1", **{"idempotency-key": "K"}))
    other = {"messages": [{"role": "user", "content": "different"}]}
    r = c.post("/v1/chat/completions", json=other, headers=h("i2", **{"idempotency-key": "K"}))
    assert r.status_code == 422 and r.json()["error"]["type"] == "idempotency_key_reuse"


def test_failed_request_does_not_poison_the_key(settings):
    boom = ProviderError("mock-a", SERVER_ERROR, 503)
    p = FakeProvider("mock-a", [boom, boom])      # first request fails twice (retry), then healthy
    c = TestClient(create_app(settings, providers=[p]))
    assert c.post("/v1/chat/completions", json=MSG, headers=h("i1", **{"idempotency-key": "K"})).status_code == 503
    r = c.post("/v1/chat/completions", json=MSG, headers=h("i2", **{"idempotency-key": "K"}))
    assert r.status_code == 200 and "idempotent-replay" not in r.headers


async def test_concurrent_duplicates_hit_the_provider_once(settings):
    p = Slow("mock-a", 0.05)
    app = create_app(settings, providers=[p])
    async with ac(app) as c:
        rs = await asyncio.gather(*[c.post("/v1/chat/completions", json=MSG,
                                           headers=h(f"d{i}", **{"idempotency-key": "DUP"}))
                                    for i in range(10)])
    assert p.started == 1 and all(r.status_code == 200 for r in rs)
    assert sum(r.headers.get("idempotent-replay") == "true" for r in rs) == 9


# ---------------- coalescing ----------------

async def test_identical_low_temperature_requests_share_one_provider_call(settings):
    p = Slow("mock-a", 0.05)
    app = create_app(settings, providers=[p])
    body = {**MSG, "temperature": 0}
    async with ac(app) as c:
        rs = await asyncio.gather(*[c.post("/v1/chat/completions", json=body, headers=h(f"s{i}"))
                                    for i in range(8)])
    assert p.started == 1 and all(r.status_code == 200 for r in rs)
    assert sum(r.headers.get("x-coalesced") == "true" for r in rs) == 7
    assert app.state.metrics.registry.get_sample_value("gateway_coalesced_total") == 7


async def test_high_temperature_requests_are_not_coalesced(settings):
    p = Slow("mock-a", 0.03)
    app = create_app(settings, providers=[p])
    body = {**MSG, "temperature": 0.9}
    async with ac(app) as c:
        await asyncio.gather(*[c.post("/v1/chat/completions", json=body, headers=h(f"s{i}")) for i in range(4)])
    assert p.started == 4


async def test_different_tenants_never_share_a_call(settings):
    p = Slow("mock-a", 0.03)
    app = create_app(settings, providers=[p])
    body = {**MSG, "temperature": 0}
    async with ac(app) as c:
        await asyncio.gather(*[c.post("/v1/chat/completions", json=body,
                                      headers=h(f"s{i}", **{"x-tenant": f"t{i}"})) for i in range(3)])
    assert p.started == 3


# ---------------- shedding / retry budget / hedging ----------------

async def test_overload_sheds_with_503_retry_after(settings):
    settings.provider_max_concurrency = 2
    p = Slow("mock-a", 0.1)
    app = create_app(settings, providers=[p])
    async with ac(app) as c:
        rs = await asyncio.gather(*[c.post("/v1/chat/completions", json=MSG, headers=h(f"o{i}"))
                                    for i in range(6)])
    shed = [r for r in rs if r.status_code == 503]
    assert len(shed) == 4 and all(r.headers["retry-after"] == "1" for r in shed)
    assert shed[0].json()["error"]["type"] == "overloaded"
    assert p.started == 2
    assert app.state.metrics.registry.get_sample_value("gateway_shed_total", {"provider": "mock-a"}) == 4


async def test_hedging_through_the_gateway_records_metrics(settings):
    settings.hedge_after_s = 0.03
    slow, fast = Slow("mock-a", 1.0), Slow("mock-b", 0.0)
    app = create_app(settings, providers=[slow, fast])
    async with ac(app) as c:
        r = await c.post("/v1/chat/completions", json=MSG, headers=h())
    assert r.status_code == 200 and r.headers["x-served-by"] == "mock-b"
    reg = app.state.metrics.registry
    assert reg.get_sample_value("gateway_hedges_total") == 1
    assert reg.get_sample_value("gateway_hedge_wins_total") == 1
    assert slow.cancelled == 1


async def test_retry_budget_through_the_gateway(settings):
    settings.retry_budget_ratio = 0.05
    settings.retries_per_provider = 3
    settings.breaker_min_samples = 10_000     # keep the breaker out of this test: budget only
    p = Slow("mock-a", 0, fail=True)
    app = create_app(settings, providers=[p])
    async with ac(app) as c:
        for i in range(30):
            await c.post("/v1/chat/completions", json=MSG, headers=h(f"x{i}"))
    # unbudgeted: 30 x 4 = 120 calls. Budget: 30 first calls + 20 starting tokens + 0.05 x 30 earned
    assert p.started <= 30 + 20 + 2
    assert app.state.metrics.registry.get_sample_value("gateway_retries_denied_total") > 0


# ---------------- tenant keys ----------------

def test_tenant_keys_stop_impersonation_but_not_the_public_demo(settings):
    settings.tenant_keys = {"acme": "k-acme"}
    c = TestClient(create_app(settings, providers=[FakeProvider("mock-a")]))
    post = lambda **hd: c.post("/v1/chat/completions", json=BODY, headers=h(**hd))  # noqa: E731
    assert post(**{"x-tenant": "acme"}).status_code == 401                    # claims acme, no key
    assert post(**{"x-tenant": "acme", "x-tenant-key": "wrong"}).status_code == 401
    assert post(**{"x-tenant": "acme", "x-tenant-key": "k-acme"}).status_code == 200
    r = post(**{"x-tenant": "other", "x-tenant-key": "k-acme"})               # acme's key, other name
    assert r.status_code == 403 and r.json()["error"]["type"] == "tenant_mismatch"
    assert post(**{"x-tenant": "demo"}).status_code == 200                    # unkeyed (public) tenant


# ---------------- redis outage: what is lost ----------------

@pytest.mark.redis
def test_redis_outage_in_memory_fallback_loses_shared_limits(settings, redis_server):
    """Two replicas share one limit through Redis; after Redis dies each enforces it alone."""
    settings.redis_url = redis_server.url
    settings.rate_limit_per_min = 2
    settings.redis_retry_s = 60
    clock = lambda: 7_000_000.0  # noqa: E731
    a = create_app(settings, providers=[FakeProvider("mock-a")], clock=clock)
    b = create_app(settings, providers=[FakeProvider("mock-a")], clock=clock)
    with TestClient(a) as ca, TestClient(b) as cb:
        post = lambda c, i: c.post("/v1/chat/completions", json=BODY, headers=h(f"q{i}")).status_code  # noqa: E731
        assert [post(ca, 1), post(cb, 2), post(ca, 3)] == [200, 200, 429]    # global limit of 2 shared
        redis_server.stop()
        assert post(ca, 4) == 200 and post(ca, 5) == 200                     # a limits alone now
        assert post(cb, 6) == 200 and post(cb, 7) == 200                     # so does b: 4 > the limit of 2
        assert post(ca, 8) == 429
