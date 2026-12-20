import pytest

from core.errors import AUTH, BAD_REQUEST, RATE_LIMITED, SERVER_ERROR, TIMEOUT, ProviderError
from exercises._target import target

route = target("exercises.failover.my_failover", "core.failover").route
pytestmark = pytest.mark.asyncio


class P:
    """Scripted provider: each call pops the next item (a reply dict, or an Exception to raise)."""

    def __init__(self, name, *script):
        self.name, self.script, self.calls = name, list(script), 0

    async def chat(self, body):
        self.calls += 1
        item = self.script.pop(0) if self.script else {"from": self.name}
        if isinstance(item, Exception):
            raise item
        return item


class Gate:
    def __init__(self, skip=None):
        self.skip, self.recorded = skip or {}, []

    async def skip_reason(self, name):
        return self.skip.get(name)

    async def record(self, name, outcome, retry_after=None):
        self.recorded.append((name, outcome))


def err(name, kind, status=None, retry_after=None):
    return ProviderError(name, kind, status, retry_after)


class Sleeps:
    def __init__(self):
        self.delays = []

    async def __call__(self, d):
        self.delays.append(d)


def outcomes(r):
    return [(a.provider, a.outcome) for a in r.attempts]


async def test_first_provider_answers():
    a, b = P("a", {"x": 1}), P("b")
    r = await route([a, b], {}, sleep=Sleeps())
    assert r.provider == "a" and r.response == {"x": 1} and outcomes(r) == [("a", "ok")] and b.calls == 0 and r.stopped is None


async def test_server_error_retries_same_provider_then_succeeds():
    a = P("a", err("a", SERVER_ERROR, 503), {"x": 2})
    sl = Sleeps()
    r = await route([a, P("b")], {}, retries=1, backoff_base_s=0.2, sleep=sl)
    assert r.provider == "a" and a.calls == 2
    assert outcomes(r) == [("a", SERVER_ERROR), ("a", "ok")]
    assert len(sl.delays) == 1 and 0.2 <= sl.delays[0] < 0.4         # base * 2**0 + jitter in [0, base)


async def test_backoff_grows_with_each_retry():
    a = P("a", err("a", TIMEOUT), err("a", TIMEOUT), err("a", TIMEOUT))
    sl = Sleeps()
    r = await route([a], {}, retries=2, backoff_base_s=1.0, sleep=sl)
    assert r.provider is None and a.calls == 3 and len(sl.delays) == 2
    assert 1.0 <= sl.delays[0] < 2.0 and 2.0 <= sl.delays[1] < 3.0


async def test_out_of_retries_moves_to_the_next_provider():
    a = P("a", err("a", SERVER_ERROR), err("a", SERVER_ERROR))
    b = P("b", {"x": 3})
    r = await route([a, b], {}, retries=1, sleep=Sleeps())
    assert r.provider == "b" and outcomes(r) == [("a", SERVER_ERROR), ("a", SERVER_ERROR), ("b", "ok")]


async def test_zero_retries_means_one_call():
    a = P("a", err("a", SERVER_ERROR))
    r = await route([a, P("b")], {}, retries=0, sleep=Sleeps())
    assert a.calls == 1 and r.provider == "b"


async def test_429_is_not_retried_and_does_not_sleep():
    a = P("a", err("a", RATE_LIMITED, 429, retry_after=7))
    sl = Sleeps()
    r = await route([a, P("b")], {}, retries=3, sleep=sl)
    assert a.calls == 1 and r.provider == "b" and sl.delays == []
    assert outcomes(r) == [("a", RATE_LIMITED), ("b", "ok")]


@pytest.mark.parametrize("kind", [AUTH, BAD_REQUEST])
async def test_auth_and_bad_request_stop_everything(kind):
    a, b = P("a", err("a", kind, 401)), P("b")
    r = await route([a, b], {}, sleep=Sleeps())
    assert r.provider is None and r.response is None and b.calls == 0 and a.calls == 1
    assert r.stopped is not None and r.stopped.provider == "a" and r.stopped.outcome == kind


async def test_everyone_failing_gives_provider_none():
    r = await route([P("a", err("a", SERVER_ERROR), err("a", SERVER_ERROR)),
                     P("b", err("b", TIMEOUT), err("b", TIMEOUT))], {}, retries=1, sleep=Sleeps())
    assert r.provider is None and r.stopped is None and len(r.attempts) == 4


async def test_unexpected_exception_counts_as_server_error():
    a = P("a", RuntimeError("boom"), RuntimeError("boom"))
    r = await route([a, P("b")], {}, retries=1, sleep=Sleeps())
    assert r.provider == "b" and outcomes(r)[:2] == [("a", SERVER_ERROR), ("a", SERVER_ERROR)]


async def test_gate_skip_is_recorded_and_the_provider_is_never_called():
    a, b = P("a"), P("b")
    gate = Gate(skip={"a": "breaker_open"})
    r = await route([a, b], {}, gate=gate, sleep=Sleeps())
    assert a.calls == 0 and r.provider == "b"
    assert outcomes(r) == [("a", "skipped_breaker_open"), ("b", "ok")]
    assert gate.recorded == [("b", "ok")]                              # skips are not reported as results


async def test_every_outcome_is_reported_to_the_gate_including_ok_and_retries():
    a = P("a", err("a", SERVER_ERROR))
    gate = Gate()
    await route([a], {}, gate=gate, retries=1, sleep=Sleeps())
    assert gate.recorded == [("a", SERVER_ERROR), ("a", "ok")]


async def test_all_skipped_gives_no_answer_and_no_calls():
    a, b = P("a"), P("b")
    r = await route([a, b], {}, gate=Gate(skip={"a": "cooldown", "b": "breaker_open"}), sleep=Sleeps())
    assert r.provider is None and a.calls == b.calls == 0 and len(r.attempts) == 2


async def test_no_providers():
    r = await route([], {}, sleep=Sleeps())
    assert r.provider is None and r.attempts == []


async def test_the_body_is_passed_through_unchanged():
    seen = []

    class Spy(P):
        async def chat(self, body):
            seen.append(body)
            return {"ok": True}

    body = {"messages": [{"role": "user", "content": "hi"}]}
    await route([Spy("a")], body, sleep=Sleeps())
    assert seen == [body]
