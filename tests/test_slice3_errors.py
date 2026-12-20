"""Slice 3: error types decide retry / skip / stop."""
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from core.breaker import Breaker
from core.errors import (
    AUTH,
    BAD_REQUEST,
    RATE_LIMITED,
    SERVER_ERROR,
    TIMEOUT,
    ProviderError,
    classify_status,
    parse_retry_after,
)
from core.failover import route
from core.health import HealthGate, MemoryStore
from main import create_app
from providers.openai_compat import OpenAICompatProvider
from tests.conftest import BODY, HEADERS, FakeProvider


class SleepRecorder:
    def __init__(self):
        self.delays = []

    async def __call__(self, d):
        self.delays.append(d)


@pytest.mark.parametrize("status,kind", [
    (500, SERVER_ERROR), (502, SERVER_ERROR), (503, SERVER_ERROR),
    (429, RATE_LIMITED), (401, AUTH), (403, AUTH),
    (400, BAD_REQUEST), (404, BAD_REQUEST), (422, BAD_REQUEST),
])
def test_classify_status(status, kind):
    assert classify_status(status) == kind


def test_parse_retry_after():
    assert parse_retry_after("5") == 5
    assert parse_retry_after(None) is None
    assert parse_retry_after("soon") is None
    assert parse_retry_after("-3") is None
    assert parse_retry_after("99999") == 300  # capped so one header can't park us forever
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0  # date in the past


async def test_timeout_retried_once_on_same_provider():
    p1 = FakeProvider("p1", [ProviderError("p1", TIMEOUT), "ok"])
    sleep = SleepRecorder()
    res = await route([p1], BODY, retries=1, backoff_base_s=0.1, sleep=sleep)
    assert res.provider == "p1" and p1.calls == 2
    assert [a.outcome for a in res.attempts] == [TIMEOUT, "ok"]
    assert len(sleep.delays) == 1
    assert 0.1 <= sleep.delays[0] < 0.2  # base * 2**0 + jitter in [0, base)


async def test_backoff_grows_exponentially():
    p1 = FakeProvider("p1", [ProviderError("p1", SERVER_ERROR, 500)] * 3)
    sleep = SleepRecorder()
    await route([p1], BODY, retries=2, backoff_base_s=0.1, sleep=sleep)
    assert 0.1 <= sleep.delays[0] < 0.2
    assert 0.2 <= sleep.delays[1] < 0.3


async def test_5xx_retried_then_next_provider():
    p1 = FakeProvider("p1", [ProviderError("p1", SERVER_ERROR, 503)] * 2)
    p2 = FakeProvider("p2", ["b"])
    res = await route([p1, p2], BODY, retries=1, sleep=SleepRecorder())
    assert p1.calls == 2 and res.provider == "p2"


async def test_429_skips_without_retry_and_respects_retry_after():
    now = [1000.0]
    gate = HealthGate(MemoryStore(), Breaker(), clock=lambda: now[0])
    p1 = FakeProvider("p1", [ProviderError("p1", RATE_LIMITED, 429, retry_after=20)])
    p2 = FakeProvider("p2", ["b", "c", "d"])
    sleep = SleepRecorder()
    res = await route([p1, p2], BODY, gate=gate, sleep=sleep)
    assert p1.calls == 1 and res.provider == "p2" and sleep.delays == []

    # still inside Retry-After window: p1 is not even called
    now[0] += 10
    res = await route([p1, p2], BODY, gate=gate, sleep=sleep)
    assert p1.calls == 1
    assert res.attempts[0].outcome == "skipped_cooldown"

    # after the window p1 is tried again
    now[0] += 11
    await route([p1, p2], BODY, gate=gate, sleep=sleep)
    assert p1.calls == 2


@pytest.mark.parametrize("status", [401, 403])
async def test_auth_error_no_retry_no_failover(status):
    p1 = FakeProvider("p1", [ProviderError("p1", AUTH, status)])
    p2 = FakeProvider("p2", ["b"])
    res = await route([p1, p2], BODY, retries=3, sleep=SleepRecorder())
    assert p1.calls == 1 and p2.calls == 0
    assert res.provider is None
    assert res.stopped.outcome == AUTH and res.stopped.status == status


def test_endpoint_auth_error_is_clear_and_logged(settings, caplog):
    p1 = FakeProvider("p1", [ProviderError("p1", AUTH, 401)])
    app = create_app(settings, providers=[p1, FakeProvider("p2", ["b"])])
    with caplog.at_level(logging.ERROR, logger="gateway"):
        r = TestClient(app).post("/v1/chat/completions", json=BODY, headers=HEADERS)
    assert r.status_code == 502
    err = r.json()["error"]
    assert err["type"] == "provider_auth_error"
    assert "p1" in err["message"] and "401" in err["message"]
    assert "x-served-by" not in r.headers
    assert any("auth" in rec.getMessage() for rec in caplog.records)


def test_endpoint_upstream_bad_request_stops(settings):
    p1 = FakeProvider("p1", [ProviderError("p1", BAD_REQUEST, 400)])
    p2 = FakeProvider("p2", ["b"])
    app = create_app(settings, providers=[p1, p2])
    r = TestClient(app).post("/v1/chat/completions", json=BODY, headers=HEADERS)
    assert r.status_code == 502 and r.json()["error"]["type"] == "provider_rejected_request"
    assert p2.calls == 0


# --- the real-provider adapter maps HTTP results to error kinds ---

def _provider(handler):
    return OpenAICompatProvider("groq", "https://example.test/chat", "k", "m", 2, 10,
                                transport=httpx.MockTransport(handler))


async def test_adapter_maps_429_with_retry_after():
    p = _provider(lambda req: httpx.Response(429, headers={"retry-after": "7"}))
    with pytest.raises(ProviderError) as e:
        await p.chat(BODY)
    assert e.value.kind == RATE_LIMITED and e.value.retry_after == 7


async def test_adapter_maps_timeout():
    def handler(req):
        raise httpx.ReadTimeout("slow", request=req)
    with pytest.raises(ProviderError) as e:
        await _provider(handler).chat(BODY)
    assert e.value.kind == TIMEOUT


async def test_adapter_maps_401_and_forces_model():
    seen = {}

    def handler(req):
        seen["body"] = req.content
        return httpx.Response(401)
    with pytest.raises(ProviderError) as e:
        await _provider(handler).chat({**BODY, "model": "expensive"})
    assert e.value.kind == AUTH
    assert b'"model":"m"' in seen["body"].replace(b" ", b"")


async def test_adapter_success():
    p = _provider(lambda req: httpx.Response(200, json={"choices": []}))
    assert await p.chat(BODY) == {"choices": []}
