"""Output contracts: an invalid answer is a provider failure of kind bad_output, so the gateway fails over."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from core.breaker import Breaker
from core.contract import contract_from_request, response_text, validate
from core.failover import route
from core.health import HealthGate, MemoryStore
from main import create_app
from tests.conftest import HEADERS, FakeProvider

SCHEMA = {"type": "object", "required": ["a"], "properties": {"a": {"type": "integer"}}}


def resp(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


# ------------------------------------------------------------------ contract parsing and validation

def test_contract_detection():
    assert contract_from_request({}, {}) is None
    assert contract_from_request({"response_format": {"type": "text"}}, {}) is None
    assert contract_from_request({"response_format": {"type": "json_object"}}, {}).kind == "json_object"
    c = contract_from_request({"response_format": {"type": "json_schema", "json_schema": {"schema": SCHEMA}}}, {})
    assert c.kind == "json_schema" and c.schema == SCHEMA
    assert contract_from_request({}, {"x-expect": "json"}).kind == "json"
    assert contract_from_request({}, {"x-expect-json": "true"}).kind == "json"


@pytest.mark.parametrize("kind,text,ok", [
    ("json", '{"a": 1}', True), ("json", "[1, 2]", True), ("json", "not json", False), ("json", "", False),
    ("json", '```json\n{"a": 1}\n```', True),
    ("json_object", '{"a": 1}', True), ("json_object", "[1]", False), ("json_object", "3", False),
])
def test_validate_kinds(kind, text, ok):
    c = contract_from_request({"response_format": {"type": "json_object"}} if kind == "json_object" else {},
                              {"x-expect": "json"} if kind == "json" else {})
    assert validate(c, resp(text))[0] is ok


def test_validate_schema():
    c = contract_from_request({"response_format": {"type": "json_schema", "json_schema": {"schema": SCHEMA}}}, {})
    assert validate(c, resp('{"a": 1}'))[0]
    assert validate(c, resp('{"a": "x"}')) == (False, "schema: a: expected integer")
    assert validate(c, resp('{"b": 1}')) == (False, "schema: missing required key 'a'")
    assert not validate(c, resp("nope"))[0]


def test_tool_calls_and_missing_content():
    c = contract_from_request({}, {"x-expect": "json"})
    tool = {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]}}]}
    assert validate(c, tool)[0]                       # a tool call is not a text answer: nothing to validate
    assert validate(c, {"choices": []}) == (False, "no content")
    assert response_text({"choices": [{"message": {"content": "x"}}]}) == "x"


# ------------------------------------------------------------------ failover

def gate(counts=True):
    return HealthGate(MemoryStore(), Breaker(), bad_output_counts=counts)


def validator():
    c = contract_from_request({}, {"x-expect": "json"})
    return lambda r: validate(c, r)


async def test_bad_output_fails_over_to_the_next_provider():
    a, b = FakeProvider("a", ["junk"]), FakeProvider("b", ['{"ok": 1}'])
    r = await route([a, b], {}, gate=gate(), validator=validator(), retries=2, backoff_base_s=0)
    assert r.provider == "b" and [x.outcome for x in r.attempts] == ["bad_output", "ok"]
    assert r.attempts[0].detail == "not valid JSON"
    assert a.calls == 1 and b.calls == 1                # no same-provider retry for bad output


async def test_every_provider_returns_junk_each_is_tried_once_then_none():
    a, b = FakeProvider("a", ["x"]), FakeProvider("b", ["y"])
    r = await route([a, b], {}, validator=validator(), retries=3, backoff_base_s=0)
    assert r.provider is None and a.calls == 1 and b.calls == 1      # no loop
    assert r.bad_output_only


async def test_bad_output_does_not_spend_the_retry_budget():
    from core.protect import RetryBudget
    rb = RetryBudget(ratio=0.5, cap=10.0, start=0.0)
    a, b = FakeProvider("a", ["x"]), FakeProvider("b", ['{"k":1}'])
    await route([a, b], {}, validator=validator(), retry_budget=rb, retries=2, backoff_base_s=0)
    assert rb.tokens == pytest.approx(0.5)               # earned 0.5, spent none


async def test_no_validator_means_no_change():
    a = FakeProvider("a", ["junk"])
    r = await route([a], {})
    assert r.provider == "a"


async def test_hedged_winner_must_be_valid():
    class Slow(FakeProvider):
        async def chat(self, body):
            await asyncio.sleep(0.15)
            return await super().chat(body)
    slow, fast = Slow("slow", ['{"ok": 1}']), FakeProvider("fast", ["junk-from-fast"])
    third = FakeProvider("third", ['{"third": 1}'])
    from core.protect import HedgeBudget
    r = await route([slow, fast, third], {}, validator=validator(), hedge_after_s=0.02,
                    hedge_budget=HedgeBudget(ratio=1.0, cap=5.0), call_timeout_s=2, backoff_base_s=0)
    assert r.provider == "slow"                          # the hedge answered first but was invalid, so it lost
    assert "bad_output" in [a.outcome for a in r.attempts]


async def test_breaker_counting_follows_the_adr_setting():
    for counts, expect_open in ((True, True), (False, False)):
        g = gate(counts)
        bad = FakeProvider("bad", ["junk"] * 20)
        good = FakeProvider("good", ['{"k": 1}'] * 20)
        for _ in range(10):
            await route([bad, good], {}, gate=g, validator=validator(), retries=0)
        assert (await g.skip_reason("bad") == "breaker_open") is expect_open
        assert await g.skip_reason("good") is None


async def test_concurrent_requests_all_heal():
    bad = FakeProvider("bad", ["junk"] * 100)
    good = FakeProvider("good", ['{"k": 1}'] * 100)
    g = gate(False)
    rs = await asyncio.gather(*[route([bad, good], {}, gate=g, validator=validator(), backoff_base_s=0)
                                for _ in range(50)])
    assert all(r.provider == "good" for r in rs) and bad.calls == 50 and good.calls == 50


# ------------------------------------------------------------------ through the gateway

def client(settings, providers, **kw):
    for k, v in kw.items():
        setattr(settings, k, v)
    return TestClient(create_app(settings, providers=providers))


def post(c, **extra):
    h = {**HEADERS, **extra.pop("headers", {})}
    return c.post("/v1/chat/completions", headers=h, json={"messages": [{"role": "user", "content": "q"}], **extra})


def test_gateway_fails_over_and_traces_the_bad_output(settings):
    c = client(settings, [FakeProvider("mock-a", ["junk"]), FakeProvider("mock-b", ['{"a": 1}'])])
    r = post(c, headers={"x-expect": "json", "x-run-id": "run1", "x-step": "1"})
    assert r.status_code == 200 and r.headers["x-served-by"] == "mock-b"
    t = c.get("/trace/req-1", headers={"authorization": "Bearer nope"})
    st = c.app.state.traces.get_request("req-1")
    assert [a["outcome"] for a in st["attempts"]] == ["bad_output", "ok"]
    assert st["flags"]["bad_output"] == [{"provider": "mock-a", "reason": "not valid JSON"}]
    assert t.status_code == 401


def test_gateway_response_format_json_object_and_schema(settings):
    c = client(settings, [FakeProvider("mock-a", ["[1]"]), FakeProvider("mock-b", ['{"a": 1}'])])
    assert post(c, response_format={"type": "json_object"}).headers["x-served-by"] == "mock-b"
    c2 = client(settings, [FakeProvider("mock-a", ['{"a": "x"}']), FakeProvider("mock-b", ['{"a": 2}'])])
    r = post(c2, response_format={"type": "json_schema", "json_schema": {"schema": SCHEMA}})
    assert r.headers["x-served-by"] == "mock-b"


def test_all_providers_bad_gives_502_with_attempts_and_is_not_cached(settings):
    c = client(settings, [FakeProvider("mock-a", ["x", "x"]), FakeProvider("mock-b", ["y", "y"])], cache_enabled=True)
    r = post(c, headers={"x-expect": "json"}, temperature=0)
    assert r.status_code == 502 and r.json()["error"]["type"] == "bad_output"
    assert [a["outcome"] for a in r.json()["error"]["attempts"]] == ["bad_output", "bad_output"]
    assert post(c, headers={"x-expect": "json", "x-request-id": "again"}, temperature=0).headers.get("x-cache") != "hit-exact"


def test_without_a_contract_junk_is_passed_through(settings):
    c = client(settings, [FakeProvider("mock-a", ["junk"]), FakeProvider("mock-b", ['{"a": 1}'])])
    assert post(c).headers["x-served-by"] == "mock-a"


def test_streaming_cannot_be_validated_and_says_so(settings):
    from providers.mock import MockProvider
    c = client(settings, [MockProvider("mock-a", latency_s=0, chunk_delay_s=0)])
    r = post(c, headers={"x-expect": "json"}, stream=True)
    assert r.status_code == 200 and r.headers["x-contract"] == "unvalidated-stream"


def test_disabled_enforcement_ignores_contracts(settings):
    c = client(settings, [FakeProvider("mock-a", ["junk"]), FakeProvider("mock-b", ['{"a": 1}'])], enforce_contracts=False)
    assert post(c, headers={"x-expect": "json"}).headers["x-served-by"] == "mock-a"


def test_counting_bad_output_lets_a_bad_prompt_take_a_single_provider_offline(settings):
    """Why ADR 0008 defaults to NOT counting: with one provider, a bad PROMPT would open its breaker
    and then the stable prompt would fail too."""
    from providers.mock import MockProvider
    results = {}
    for counts in (False, True):
        c = client(settings, [MockProvider("mock-a", latency_s=0)], bad_output_counts_toward_breaker=counts)
        bad = [post(c, headers={"x-expect": "json", "x-request-id": f"b{counts}{i}", "x-prompt": "demo-json",
                                "x-prompt-key": "x"}).status_code for i in range(8)]
        c.app.state.prompts.start_rollout("demo-json", "v1", "v2", 0)      # now everyone gets the good prompt
        good = post(c, headers={"x-expect": "json", "x-request-id": f"g{counts}", "x-prompt": "demo-json"}).status_code
        results[counts] = good
    assert results[False] == 200 and results[True] == 503
