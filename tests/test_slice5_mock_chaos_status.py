"""Slice 5: mock provider, chaos switch, /status."""
import time

import pytest
from fastapi.testclient import TestClient

from core.chaos import ChaosProvider, ChaosSwitch
from core.errors import SERVER_ERROR, TIMEOUT, ProviderError
from core.failover import route
from core.health import MemoryStore
from main import create_app
from providers.mock import MockProvider
from tests.conftest import BODY, HEADERS, FakeProvider


class RealFake(FakeProvider):
    is_real = True


@pytest.fixture
def s(settings):
    settings.chaos_token = "secret-chaos"
    settings.chaos_slow_s = 0.05
    settings.mock_latency_s = 0
    return settings


def app_with(s, providers=None, clock=None):
    providers = providers or [MockProvider("mock-a", latency_s=0), MockProvider("mock-b", latency_s=0)]
    return TestClient(create_app(s, providers=providers, clock=clock or time.time))


def post(c, rid="r"):
    return c.post("/v1/chat/completions", json=BODY, headers={**HEADERS, "x-request-id": rid})


# ---- mock provider ----

async def test_mock_is_labelled_and_openai_shaped():
    m = MockProvider("mock-a", latency_s=0)
    assert m.is_real is False and "mock" in m.name
    out = await m.chat(BODY)
    assert out["model"] == "mock"
    assert out["choices"][0]["message"]["content"].startswith("[mock]")


def test_mock_name_must_say_mock():
    with pytest.raises(ValueError):
        MockProvider("backup")


# ---- chaos wrapper ----

async def test_chaos_fail_and_ok():
    sw = ChaosSwitch(MemoryStore())
    p = ChaosProvider(FakeProvider("p1", ["x", "y"]), sw, slow_s=0)
    await sw.set_mode("p1", "fail")
    with pytest.raises(ProviderError) as e:
        await p.chat(BODY)
    assert e.value.kind == SERVER_ERROR and e.value.status == 503
    await sw.set_mode("p1", "ok")
    assert await p.chat(BODY)


async def test_chaos_slow_adds_latency():
    sw = ChaosSwitch(MemoryStore())
    p = ChaosProvider(FakeProvider("p1"), sw, slow_s=0.05)
    await sw.set_mode("p1", "slow")
    t = time.perf_counter()
    await p.chat(BODY)
    assert time.perf_counter() - t >= 0.05


async def test_gateway_enforces_call_timeout():
    sw = ChaosSwitch(MemoryStore())
    p = ChaosProvider(FakeProvider("p1"), sw, slow_s=1.0)
    await sw.set_mode("p1", "slow")
    res = await route([p], BODY, retries=0, call_timeout_s=0.05)
    assert res.attempts[0].outcome == TIMEOUT


# ---- chaos endpoint ----

def test_chaos_on_mock_needs_no_token(s):
    c = app_with(s)
    r = c.post("/chaos/mock-a?mode=fail")
    assert r.status_code == 200 and r.json() == {"provider": "mock-a", "mode": "fail"}


def test_chaos_on_real_provider_needs_token(s):
    c = app_with(s, [RealFake("groq"), MockProvider("mock-a", latency_s=0)])
    assert c.post("/chaos/groq?mode=fail").status_code == 403
    assert c.post("/chaos/groq?mode=fail", headers={"x-chaos-token": "nope"}).status_code == 403
    r = c.post("/chaos/groq?mode=fail", headers={"x-chaos-token": "secret-chaos"})
    assert r.status_code == 200


def test_chaos_on_real_disabled_when_no_token_configured(s):
    s.chaos_token = ""
    c = app_with(s, [RealFake("groq")])
    assert c.post("/chaos/groq?mode=fail", headers={"x-chaos-token": ""}).status_code == 403


def test_chaos_unknown_provider_and_bad_mode(s):
    c = app_with(s)
    assert c.post("/chaos/nope?mode=fail").status_code == 404
    assert c.post("/chaos/mock-a?mode=explode").status_code == 400


# ---- definition of done: chaos changes x-served-by, then recovers ----

def test_chaos_moves_traffic_and_breaker_recovers(s):
    now = [1000.0]
    c = app_with(s, clock=lambda: now[0])
    assert post(c).headers["x-served-by"] == "mock-a"

    c.post("/chaos/mock-a?mode=fail")
    for i in range(3):  # 3 requests x (1 call + 1 retry) = 6 failures -> breaker opens
        assert post(c, f"f{i}").headers["x-served-by"] == "mock-b"
    status = c.get("/status").json()
    a = next(p for p in status["providers"] if p["name"] == "mock-a")
    assert a["breaker"] == "open" and a["chaos"] == "fail" and a["cooldown_left_s"] == 30

    c.post("/chaos/mock-a?mode=ok")
    assert post(c).headers["x-served-by"] == "mock-b"  # still open
    now[0] += 30
    assert post(c).headers["x-served-by"] == "mock-a"  # probe ok -> closed
    a = next(p for p in c.get("/status").json()["providers"] if p["name"] == "mock-a")
    assert a["breaker"] == "closed"


# ---- /status ----

def test_status_shape_and_last_50(s):
    c = app_with(s, [RealFake("groq", [ProviderError("groq", SERVER_ERROR, 500)] * 200),
                     MockProvider("mock-a", latency_s=0)])
    for i in range(55):
        post(c, f"req-{i}")
    st = c.get("/status").json()
    kinds = {p["name"]: p["kind"] for p in st["providers"]}
    assert kinds == {"groq": "real", "mock-a": "mock"}
    for p in st["providers"]:
        assert {"breaker", "cooldown_left_s", "chaos"} <= p.keys()
    reqs = st["requests"]
    assert len(reqs) == 50
    assert reqs[0]["request_id"] == "req-54"  # newest first
    oldest = reqs[-1]  # req-5: groq's breaker is open by now, so it is skipped
    assert oldest["request_id"] == "req-5"
    assert oldest["served_by"] == "mock-a" and oldest["status"] == 200
    assert "latency_ms" in oldest and oldest["failovers"] == 0
    assert [(a["provider"], a["outcome"]) for a in oldest["attempts"]] == [
        ("groq", "skipped_breaker_open"), ("mock-a", "ok")]


def test_status_records_failover_count(s):
    c = app_with(s, [RealFake("groq", [ProviderError("groq", SERVER_ERROR, 500)] * 2),
                     MockProvider("mock-a", latency_s=0)])
    post(c)
    r = c.get("/status").json()["requests"][0]
    assert r["failovers"] == 1
    assert [a["provider"] for a in r["attempts"]] == ["groq", "groq", "mock-a"]
