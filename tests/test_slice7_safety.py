"""Slice 7: public-demo safety."""
import pytest
from fastapi.testclient import TestClient

from core.health import MemoryStore
from core.metrics import Metrics
from core.safety import clamp_body, client_ip, real_providers_allowed
from core.state import FallbackStore
from main import create_app
from providers.mock import MockProvider
from tests.conftest import BODY, HEADERS, PUBLIC_HEADERS, FakeProvider
from tests.test_slice6_state import DictRedis


class RealFake(FakeProvider):
    is_real = True


class Recorder(FakeProvider):
    """Remembers the body the gateway forwarded."""

    async def chat(self, body):
        self.last_body = body
        return await super().chat(body)


def make(settings, providers=None, clock=None):
    providers = providers or [RealFake("groq"), MockProvider("mock-a", latency_s=0)]
    # Fixed clock by default so a minute boundary can't split a rate-limit window.
    clock = clock or (lambda: 6_000_000.0)
    return TestClient(create_app(settings, providers=providers, clock=clock)), providers


def chat(c, headers=None, body=None, rid="r"):
    h = {**(headers if headers is not None else PUBLIC_HEADERS), "x-request-id": rid}
    return c.post("/v1/chat/completions", json=body or BODY, headers=h)


# ---------------- who may reach real providers ----------------

def test_public_caller_only_reaches_mock(settings):
    c, (groq, _) = make(settings)
    r = chat(c)
    assert r.status_code == 200 and r.headers["x-served-by"] == "mock-a"
    assert groq.calls == 0


def test_wrong_key_is_treated_as_public(settings):
    c, (groq, _) = make(settings)
    r = chat(c, {**PUBLIC_HEADERS, "authorization": "Bearer guess"})
    assert r.headers["x-served-by"] == "mock-a" and groq.calls == 0


def test_valid_key_with_flag_reaches_real(settings):
    c, (groq, _) = make(settings)
    assert chat(c, HEADERS).headers["x-served-by"] == "groq"


def test_valid_key_without_flag_is_still_mock_only(settings):
    settings.demo_use_real_providers = False
    c, (groq, _) = make(settings)
    assert chat(c, HEADERS).headers["x-served-by"] == "mock-a" and groq.calls == 0


def test_no_key_configured_means_nobody_reaches_real(settings):
    settings.gateway_api_key = ""
    assert not real_providers_allowed("Bearer ", settings)
    assert not real_providers_allowed(None, settings)


def test_public_caller_gets_503_if_there_is_no_mock(settings):
    c, _ = make(settings, [RealFake("groq")])
    r = chat(c)
    assert r.status_code == 503


# ---------------- per-IP rate limit ----------------

def test_rate_limit_per_ip_and_window_reset(settings):
    settings.rate_limit_per_min = 3
    now = [60_000.0]
    c, _ = make(settings, clock=lambda: now[0])
    assert [chat(c, rid=str(i)).status_code for i in range(3)] == [200] * 3
    r = chat(c, rid="4")
    assert r.status_code == 429 and r.json()["error"]["type"] == "rate_limited"
    assert 0 < int(r.headers["retry-after"]) <= 60
    now[0] += 60  # next minute window
    assert chat(c, rid="5").status_code == 200


def test_forwarded_for_only_used_when_trusted(settings):
    settings.rate_limit_per_min = 1
    c, _ = make(settings)
    h = {**PUBLIC_HEADERS, "x-forwarded-for": "1.1.1.1"}
    assert chat(c, h).status_code == 200
    # not trusted: x-forwarded-for is ignored, same client IP -> limited
    assert chat(c, {**PUBLIC_HEADERS, "x-forwarded-for": "2.2.2.2"}).status_code == 429

    settings.trust_proxy_headers = True
    c, _ = make(settings)
    assert chat(c, {**PUBLIC_HEADERS, "x-forwarded-for": "1.1.1.1, 10.0.0.1"}).status_code == 200
    assert chat(c, {**PUBLIC_HEADERS, "x-forwarded-for": "2.2.2.2"}).status_code == 200
    assert chat(c, {**PUBLIC_HEADERS, "x-forwarded-for": "1.1.1.1"}).status_code == 429


def test_client_ip_helper():
    class Req:
        headers = {"x-forwarded-for": " 9.9.9.9 , 10.0.0.1"}
        client = type("C", (), {"host": "127.0.0.1"})()
    assert client_ip(Req(), trust_proxy=False) == "127.0.0.1"
    assert client_ip(Req(), trust_proxy=True) == "9.9.9.9"


def test_chaos_endpoint_is_rate_limited(settings):
    settings.rate_limit_per_min = 2
    c, _ = make(settings)
    codes = [c.post("/chaos/mock-a?mode=ok").status_code for _ in range(3)]
    assert codes == [200, 200, 429]


# ---------------- global daily cap ----------------

def test_daily_cap_and_reset_next_utc_day(settings):
    settings.daily_cap = 2
    now = [86_400.0 * 20_000 + 10]  # 10 s after a UTC midnight
    c, _ = make(settings, clock=lambda: now[0])
    assert [chat(c, rid=str(i)).status_code for i in range(2)] == [200, 200]
    r = chat(c, rid="3")
    assert r.status_code == 429 and r.json()["error"]["type"] == "daily_cap_reached"
    assert int(r.headers["retry-after"]) == 86_400 - 10
    now[0] += 86_400
    assert chat(c, rid="4").status_code == 200


def test_rate_limited_requests_do_not_use_up_daily_cap(settings):
    settings.rate_limit_per_min = 1
    settings.daily_cap = 2
    c, _ = make(settings)
    chat(c, rid="1")
    for i in range(5):
        assert chat(c, rid=f"x{i}").json()["error"]["type"] == "rate_limited"
    settings.trust_proxy_headers = True  # same app; a second IP can still use the cap
    r = chat(c, {**PUBLIC_HEADERS, "x-forwarded-for": "5.5.5.5"}, rid="2")
    assert r.status_code == 200


# ---------------- input / output clamps ----------------

def test_input_too_long_is_413(settings):
    settings.max_input_chars = 10
    c, _ = make(settings)
    r = chat(c, body={"messages": [{"role": "user", "content": "x" * 11}]})
    assert r.status_code == 413 and r.json()["error"]["type"] == "input_too_long"


def test_list_content_parts_are_counted_too(settings):
    settings.max_input_chars = 10
    body = {"messages": [{"role": "user", "content": [{"type": "text", "text": "y" * 11}]}]}
    _, err = clamp_body(body, settings)
    assert err == "input_too_long"


def test_too_many_messages_is_413(settings):
    c, _ = make(settings)
    r = chat(c, body={"messages": [{"role": "user", "content": "a"}] * 51})
    assert r.status_code == 413


@pytest.mark.parametrize("asked,expected", [(None, 256), (50, 50), (99_999, 256)])
def test_output_tokens_clamped(settings, asked, expected):
    rec = Recorder("mock-rec")
    c, _ = make(settings, [rec])
    body = {"messages": [{"role": "user", "content": "hi"}]}
    if asked is not None:
        body["max_tokens"] = asked
    chat(c, body=body)
    assert rec.last_body["max_tokens"] == expected


def test_only_safe_fields_are_forwarded(settings):
    rec = Recorder("mock-rec")
    c, _ = make(settings, [rec])
    chat(c, body={"messages": [{"role": "user", "content": "hi"}], "n": 5, "model": "gpt-x",
                  "temperature": 0.3, "max_completion_tokens": 10_000, "logit_bias": {"1": 1}})
    assert set(rec.last_body) == {"messages", "max_tokens", "temperature"}
    assert rec.last_body["max_tokens"] == 256


def test_tools_are_for_trusted_callers_only(settings):
    rec = Recorder("mock-rec")
    c, _ = make(settings, [rec])
    body = {"messages": [{"role": "user", "content": "hi"}], "tools": [{"type": "function"}]}
    pub = c.post("/v1/chat/completions", json=body, headers=PUBLIC_HEADERS)
    assert pub.status_code == 400 and pub.json()["error"]["type"] == "tools_not_allowed"
    assert chat(c, HEADERS, body=body).status_code == 200   # trusted caller
    assert rec.last_body["tools"] == [{"type": "function"}]


# ---------------- CORS ----------------

def _preflight(c, origin):
    return c.options("/v1/chat/completions", headers={
        "origin": origin, "access-control-request-method": "POST",
        "access-control-request-headers": "x-tenant,x-feature,x-request-id,content-type"})


def test_cors_allowlist(settings):
    settings.allowed_origins = ["https://demo.example"]
    c, _ = make(settings)
    ok = _preflight(c, "https://demo.example")
    assert ok.headers.get("access-control-allow-origin") == "https://demo.example"
    bad = _preflight(c, "https://evil.example")
    assert "access-control-allow-origin" not in bad.headers
    r = chat(c, {**PUBLIC_HEADERS, "origin": "https://demo.example"})
    assert "x-served-by" in r.headers.get("access-control-expose-headers", "").lower()


def test_browser_cannot_send_chaos_token(settings):
    settings.allowed_origins = ["https://demo.example"]
    c, _ = make(settings)
    r = c.options("/chaos/groq", headers={
        "origin": "https://demo.example", "access-control-request-method": "POST",
        "access-control-request-headers": "x-chaos-token"})
    assert r.status_code == 400  # header not in the CORS allowlist


# ---------------- counters work through Redis and memory ----------------

async def test_incr_memory_and_redis_store():
    mem = MemoryStore()
    assert [await mem.incr("k", 60) for _ in range(3)] == [1, 2, 3]

    class IncrRedis(DictRedis):
        async def incr(self, k):
            self._check()
            self.data[k] = int(self.data.get(k, 0)) + 1
            return self.data[k]

        async def expire(self, k, s, nx=False):
            self._check()

    r = IncrRedis()
    store = FallbackStore(r, Metrics())
    assert [await store.incr("k", 60) for _ in range(2)] == [1, 2]
    r.down = True
    assert await store.incr("k", 60) == 1   # memory counter starts fresh
    await store.close()


def test_proxy_hops_pick_the_address_the_trusted_proxy_appended():
    class Req:
        headers = {"x-forwarded-for": "6.6.6.6, 9.9.9.9"}     # the client forged the first entry
        client = type("C", (), {"host": "127.0.0.1"})()
    assert client_ip(Req(), trust_proxy=True) == "6.6.6.6"                 # default (hops 0): first entry, spoofable
    assert client_ip(Req(), trust_proxy=True, proxy_hops=1) == "9.9.9.9"  # one trusted appending proxy: last entry
    assert client_ip(Req(), trust_proxy=True, proxy_hops=2) == "6.6.6.6"
    assert client_ip(Req(), trust_proxy=True, proxy_hops=5) == "6.6.6.6"   # fewer entries than hops: leftmost
    assert client_ip(Req(), trust_proxy=False, proxy_hops=1) == "127.0.0.1"


def test_forged_forwarded_for_can_dodge_the_limit_unless_proxy_hops_is_set(settings):
    settings.rate_limit_per_min = 2
    settings.trust_proxy_headers = True
    c, _ = make(settings)
    forged = [chat(c, {**PUBLIC_HEADERS, "x-request-id": f"f{i}", "x-forwarded-for": f"6.6.6.{i}, 9.9.9.9"}).status_code
              for i in range(4)]
    assert forged == [200, 200, 200, 200]                  # documented risk when the proxy APPENDS
    settings.proxy_hops = 1
    c, _ = make(settings)
    safe = [chat(c, {**PUBLIC_HEADERS, "x-request-id": f"g{i}", "x-forwarded-for": f"6.6.6.{i}, 9.9.9.9"}).status_code
            for i in range(4)]
    assert safe == [200, 200, 429, 429]
