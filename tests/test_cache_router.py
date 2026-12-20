"""Cache (exact + semantic, namespaced, bounded) and cost-aware routing (modes, cascade, headers)."""
import pytest
from fastapi.testclient import TestClient

from core.cache import ResponseCache, cacheable_request, cacheable_response, namespace
from core.embed import TrigramHashEmbedder, cosine
from core.router import Router, complexity, validate_reply
from main import create_app
from tests.conftest import HEADERS, FakeProvider


def body(text, temperature=0, system=None):
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": text}]
    return {"model": "m", "messages": msgs, "temperature": temperature}


RESP = {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]}


def test_what_may_be_cached():
    assert cacheable_request(body("x"), 0.2)
    assert not cacheable_request(body("x", temperature=0.9), 0.2)
    assert not cacheable_request({**body("x"), "tools": [{"type": "function"}]}, 0.2)
    assert not cacheable_request({"messages": [{"role": "user", "content": "x"}]}, 0.2)   # no temperature
    assert cacheable_response(RESP)
    assert not cacheable_response({"choices": [{"message": {"content": "  "}}]})
    assert not cacheable_response({"choices": [{"message": {"content": "a"}, "finish_reason": "length"}]})
    assert not cacheable_response(None)


def test_namespaces_isolate_tenant_system_prompt_and_trust():
    b = body("q", system="s1")
    base = namespace("t1", "f", False, b)
    assert base != namespace("t2", "f", False, b)
    assert base != namespace("t1", "f", True, b)
    assert base != namespace("t1", "f", False, body("q", system="s2"))
    assert base == namespace("t1", "f", False, body("different user text", system="s1"))


@pytest.mark.asyncio
async def test_exact_then_semantic_and_never_across_namespaces():
    c = ResponseCache(TrigramHashEmbedder(), threshold=0.8)
    await c.store("A", body("What is the capital of France?"), RESP)
    assert (await c.lookup("A", body("What is the capital of France?")))[1] == "hit-exact"
    assert (await c.lookup("A", body("what is the capital of france")))[1] == "hit-semantic"
    assert (await c.lookup("B", body("What is the capital of France?")))[1] == "miss"
    assert (await c.lookup("A", body("Write a poem about the sea in autumn")))[1] == "miss"


@pytest.mark.asyncio
async def test_bounded_lru_and_ttl():
    now = [0.0]
    c = ResponseCache(None, max_entries=2, ttl_s=10, clock=lambda: now[0])
    for t in ("a", "b"):
        await c.store("N", body(t), RESP)
    await c.lookup("N", body("a"))                       # a becomes most recent
    await c.store("N", body("c"), RESP)                  # evicts b
    assert (await c.lookup("N", body("b")))[1] == "miss"
    assert (await c.lookup("N", body("a")))[1] == "hit-exact"
    now[0] = 11
    assert (await c.lookup("N", body("a")))[1] == "miss" and len(c) == 0


def test_embedder_is_unit_length_and_stable():
    e = TrigramHashEmbedder()
    v = e.vector("hello world")
    assert abs(cosine(v, v) - 1) < 1e-9 and v == e.vector("hello world")


def test_complexity_orders_easy_below_hard():
    easy = complexity([{"role": "user", "content": "Say hi."}])
    hard = complexity([{"role": "user", "content": "Explain step by step why this holds, compare two approaches, "
                        "and return JSON with exactly 3 keys. Do not use prose? Why? How?\n```def f(): pass```" + "x" * 800}])
    assert easy < 0.35 <= hard


def test_validate_reply_catches_the_checkable_failures():
    b = body("Return JSON please")
    assert validate_reply(b, '{"a":1}', "stop")[0]
    assert validate_reply(b, 'sure: {"a":1} ok', "stop")[0]
    assert validate_reply(b, "not json", "stop") == (False, "invalid_json")
    assert validate_reply(body("x"), "", "stop") == (False, "empty")
    assert validate_reply(body("x"), "abc", "length") == (False, "truncated")
    assert validate_reply(body("x"), "I cannot help with that", "stop") == (False, "refusal")


def test_router_modes_pick_tiers_and_keep_failover():
    cheap, strong = FakeProvider("mock-cheap"), FakeProvider("mock-b")
    provs = [strong, cheap]
    hard = {"messages": [{"role": "user", "content": "Explain why, step by step. " * 80}]}
    easy = {"messages": [{"role": "user", "content": "hi"}]}
    r = Router("complexity")
    assert r.plan(provs, easy).providers[0] is cheap and r.plan(provs, hard).providers[0] is strong
    assert len(r.plan(provs, easy).providers) == 2                    # the other tier stays as failover
    assert Router("off").plan(provs, easy).providers == provs
    assert Router("off").plan(provs, easy, override="strong").providers[0] is strong
    assert Router("cheap").plan([strong], easy).reason.endswith("only one tier configured")
    with pytest.raises(ValueError):
        Router("nope")


def make(settings, **kw):
    for k, v in kw.items():
        setattr(settings, k, v)
    cheap, strong = FakeProvider("mock-cheap"), FakeProvider("mock-b")
    return TestClient(create_app(settings, providers=[strong, cheap])), cheap, strong


def test_gateway_cache_hit_skips_the_provider_and_sets_headers(settings):
    c, cheap, strong = make(settings, cache_enabled=True)
    req = {"messages": [{"role": "user", "content": "ping"}], "temperature": 0}
    a = c.post("/v1/chat/completions", json=req, headers=HEADERS)
    b = c.post("/v1/chat/completions", json=req, headers=HEADERS)
    assert a.headers["x-cache"] == "miss" and b.headers["x-cache"] == "hit-exact"
    assert b.headers["x-served-by"] == "cache" and b.headers["x-cost-estimate-usd"] == "0.00000000"
    assert b.json() == a.json() and cheap.calls + strong.calls == 1


def test_gateway_hot_temperature_is_not_cached(settings):
    c, cheap, strong = make(settings, cache_enabled=True)
    req = {"messages": [{"role": "user", "content": "ping"}], "temperature": 1.0}
    assert c.post("/v1/chat/completions", json=req, headers=HEADERS).headers["x-cache"] == "bypass"
    assert c.post("/v1/chat/completions", json=req, headers=HEADERS).headers["x-cache"] == "bypass"
    assert cheap.calls + strong.calls == 2


def test_gateway_routing_reason_header_and_tier(settings):
    c, cheap, strong = make(settings, routing_mode="complexity")
    r = c.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "hi"}]}, headers=HEADERS)
    assert r.headers["x-served-by"] == "mock-cheap" and "complexity=" in r.headers["x-routing-reason"]
    r = c.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "hi"}]},
               headers={**HEADERS, "x-routing": "strong"})
    assert r.headers["x-served-by"] == "mock-b" and r.headers["x-routing-reason"] == "forced strong tier"


def test_cascade_escalates_on_invalid_output_and_records_why(settings):
    settings.routing_mode = "cascade"
    class JsonCheap(FakeProvider):
        async def chat(self, body):
            self.calls += 1
            return {"choices": [{"message": {"role": "assistant", "content": "sorry, no"}, "finish_reason": "stop"}]}
    cheap, strong = JsonCheap("mock-cheap"), FakeProvider("mock-b", script=['{"a": 1}'])
    c = TestClient(create_app(settings, providers=[strong, cheap]))
    r = c.post("/v1/chat/completions", headers=HEADERS,
               json={"messages": [{"role": "user", "content": "Reply with JSON"}]})
    assert r.headers["x-served-by"] == "mock-b" and "escalated: invalid_json" in r.headers["x-routing-reason"]
    assert cheap.calls == 1 and strong.calls == 1
    ok = c.post("/v1/chat/completions", headers=HEADERS,
                json={"messages": [{"role": "user", "content": "just chat"}]})
    assert ok.headers["x-served-by"] == "mock-cheap" and "escalated" not in ok.headers["x-routing-reason"]


def test_cascade_keeps_cheap_answer_if_strong_tier_is_down(settings):
    from core.errors import SERVER_ERROR, ProviderError
    settings.routing_mode = "cascade"
    settings.retries_per_provider = 0
    strong = FakeProvider("mock-b", script=[ProviderError("mock-b", SERVER_ERROR, 500)] * 3)
    cheap = FakeProvider("mock-cheap", script=[""])
    c = TestClient(create_app(settings, providers=[strong, cheap]))
    r = c.post("/v1/chat/completions", headers=HEADERS, json={"messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 200 and r.headers["x-served-by"] == "mock-cheap"
