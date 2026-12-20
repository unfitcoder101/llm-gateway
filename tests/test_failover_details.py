"""Detail-level tests for failover / breaker / limiter. Written after a first mutation-testing run
showed these behaviours were not pinned down (see docs/results/mutation.md)."""
import asyncio

import pytest

import core.failover as fo
from core.breaker import CLOSED, HALF_OPEN, OPEN, Breaker, BreakerState
from core.errors import RATE_LIMITED, SERVER_ERROR, TIMEOUT, ProviderError
from core.failover import HEDGE_CANCELLED, route
from core.health import HealthGate, MemoryStore
from core.limiter import window_decide
from core.protect import ConcurrencyLimiter, HedgeBudget, RetryBudget
from tests.test_protect import BODY, Slow, gate


class Raises(Slow):
    def __init__(self, name, exc, delay=0.0):
        super().__init__(name, delay)
        self.exc = exc

    async def chat(self, body):
        self.started += 1
        await asyncio.sleep(self.delay)
        raise self.exc


class Echo(Slow):
    def __init__(self, name, delay=0.0):
        super().__init__(name, delay)
        self.bodies = []

    async def chat(self, body):
        self.bodies.append(body)
        return await super().chat(body)


async def test_attempt_records_provider_outcome_latency_and_status():
    ok = await route([Slow("a", 0.03)], BODY)
    a = ok.attempts[0]
    assert (a.provider, a.outcome, a.status) == ("a", "ok", None)
    assert 25 <= a.latency_ms < 1000 and a.latency_ms == round(a.latency_ms, 1)

    boom = await route([Raises("b", ProviderError("b", SERVER_ERROR, 503), 0.02)], BODY, retries=0)
    a = boom.attempts[0]
    assert (a.provider, a.outcome, a.status) == ("b", SERVER_ERROR, 503) and a.latency_ms >= 15

    bug = await route([Raises("c", RuntimeError("bug"), 0.0)], BODY, retries=0)
    assert (bug.attempts[0].provider, bug.attempts[0].outcome) == ("c", SERVER_ERROR)
    assert bug.attempts[0].latency_ms is not None

    slow = await route([Slow("d", 5)], BODY, retries=0, call_timeout_s=0.05)
    a = slow.attempts[0]
    assert (a.provider, a.outcome) == ("d", TIMEOUT) and 40 <= a.latency_ms < 1000


def test_ms_converts_seconds_to_milliseconds_with_one_decimal(monkeypatch):
    monkeypatch.setattr(fo.time, "perf_counter", lambda: 10.1234)
    assert fo._ms(10.0) == 123.4
    monkeypatch.setattr(fo.time, "perf_counter", lambda: 10.0)
    assert fo._ms(10.0) == 0.0


async def test_retries_count_is_exact():
    p = Raises("a", ProviderError("a", SERVER_ERROR, 503))
    await route([p], BODY, retries=0)
    assert p.started == 1
    p2 = Raises("a", ProviderError("a", SERVER_ERROR, 503))
    await route([p2], BODY, retries=2, backoff_base_s=0, sleep=lambda d: asyncio.sleep(0))
    assert p2.started == 3


async def test_denied_retry_is_counted_once_and_stops_retrying():
    p = Raises("a", ProviderError("a", SERVER_ERROR, 503))
    r = await route([p], BODY, retries=5, retry_budget=RetryBudget(ratio=0, cap=1, start=0),
                    sleep=lambda d: asyncio.sleep(0))
    assert r.retries_denied == 1 and p.started == 1


async def test_shed_is_counted_per_skipped_provider():
    lim = ConcurrencyLimiter(1)
    assert lim.try_acquire("a") and lim.try_acquire("b")      # both providers already full
    r = await route([Slow("a"), Slow("b")], BODY, limiter=lim)
    assert r.shed == 2 and [a.outcome for a in r.attempts] == ["skipped_overloaded"] * 2
    assert r.all_shed and r.provider is None


async def test_hedge_counters_names_and_body_are_exact():
    slow, fast = Echo("slow", 0.5), Echo("fast", 0.0)
    r = await route([slow, fast], BODY, hedge_after_s=0.02, hedge_budget=HedgeBudget(0, 5, 5),
                    call_timeout_s=3)
    assert (r.hedges, r.hedge_wins, r.provider) == (1, 1, "fast")
    assert [(a.provider, a.outcome) for a in r.attempts] == [("fast", "ok"), ("slow", HEDGE_CANCELLED)]
    assert fast.bodies == [BODY] and slow.bodies == [BODY]       # the backup got the same request


async def test_backup_gets_the_call_timeout():
    r = await route([Slow("a", 5), Slow("b", 5)], BODY, hedge_after_s=0.02, call_timeout_s=0.1,
                    retries=0, hedge_budget=HedgeBudget(0, 5, 5))
    assert r.provider is None
    assert sorted(a.outcome for a in r.attempts) == [TIMEOUT, TIMEOUT]


async def test_hedge_never_uses_a_provider_the_breaker_has_opened():
    g = gate()
    for _ in range(6):
        await g.record("b", SERVER_ERROR)             # opens b's breaker
    slow, b, c = Slow("a", 0.3), Slow("b", 0.0), Slow("c", 0.0)
    r = await route([slow, b, c], BODY, gate=g, hedge_after_s=0.02, hedge_budget=HedgeBudget(0, 5, 5))
    assert r.provider == "c" and b.started == 0


async def test_hedge_skips_a_provider_that_is_at_its_concurrency_limit():
    lim = ConcurrencyLimiter(1)
    assert lim.try_acquire("b")                       # b is full
    a, b, c = Slow("a", 0.3), Slow("b", 0.0), Slow("c", 0.0)
    r = await route([a, b, c], BODY, limiter=lim, hedge_after_s=0.02, hedge_budget=HedgeBudget(0, 5, 5))
    assert r.provider == "c" and b.started == 0 and r.shed == 1
    assert lim.inflight == {"b": 1, "a": 0, "c": 0}   # every slot we took was returned


async def test_hedge_budget_denial_returns_the_backup_slot():
    lim = ConcurrencyLimiter(1)
    a, b = Slow("a", 0.1), Slow("b", 0.0)
    r = await route([a, b], BODY, limiter=lim, hedge_after_s=0.02,
                    hedge_budget=HedgeBudget(ratio=0, cap=1, start=0))
    assert r.provider == "a" and r.hedges == 0 and lim.inflight == {"a": 0, "b": 0}


async def test_429_during_a_hedge_still_sets_the_providers_cooldown():
    store = MemoryStore()
    g = HealthGate(store, Breaker(), clock=lambda: 1000.0)
    a = Raises("a", ProviderError("a", RATE_LIMITED, 429, retry_after=7), delay=0.05)
    b = Slow("b", 0.2)
    r = await route([a, b], BODY, gate=g, hedge_after_s=0.01, retries=0, hedge_budget=HedgeBudget(0, 5, 5))
    assert r.provider == "b"
    assert await store.get_json("cooldown:a") == 1007.0


async def test_hedged_failure_of_primary_alone_is_retried_like_normal():
    a = Raises("a", ProviderError("a", SERVER_ERROR, 503), delay=0.03)
    r = await route([a], BODY, hedge_after_s=0.01, retries=1, backoff_base_s=0,
                    sleep=lambda d: asyncio.sleep(0))
    assert a.started == 2 and [x.outcome for x in r.attempts] == [SERVER_ERROR, SERVER_ERROR]


async def test_cancelling_a_route_cancels_both_hedged_calls():
    a, b = Slow("a", 5), Slow("b", 5)
    t = asyncio.create_task(route([a, b], BODY, hedge_after_s=0.02, hedge_budget=HedgeBudget(0, 5, 5),
                                  call_timeout_s=30))
    await asyncio.sleep(0.1)
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    assert a.cancelled == 1 and b.cancelled == 1


# ---------------- breaker ----------------

def test_cooldown_left_is_exact_and_zero_unless_open():
    br = Breaker(open_s=30)
    opened = BreakerState(OPEN, [], opened_at=100.0)
    assert br.cooldown_left(opened, 112.34) == 17.7
    assert br.cooldown_left(opened, 130.0) == 0.0 and br.cooldown_left(opened, 500.0) == 0.0
    assert br.cooldown_left(BreakerState(), 100.0) == 0.0
    assert br.cooldown_left(BreakerState(HALF_OPEN, []), 100.0) == 0.0


def test_open_breaker_keeps_history_cleared_and_half_open_keeps_window():
    br = Breaker(window=4, min_samples=2, failure_ratio=0.5, open_s=10)
    st = BreakerState()
    for ok in (False, False):
        st = br.record(st, ok, now=0.0)
    assert st.state == OPEN and st.window == [] and st.opened_at == 0.0
    allowed, half = br.allow(st, now=10.0)
    assert allowed and half.state == HALF_OPEN and half.probes == 1 and half.half_open_at == 10.0
    assert half.opened_at == 0.0


def test_lost_probes_are_rearmed_exactly_at_open_s():
    br = Breaker(open_s=10, half_open_probes=2)
    st = BreakerState(HALF_OPEN, [], opened_at=0.0, half_open_at=0.0, probes=2)
    assert not br.allow(st, now=9.99)[0]                 # probes are out, not yet re-armed
    allowed, st2 = br.allow(st, now=10.0)                # boundary: re-armed
    assert allowed and st2.probes == 1 and st2.half_open_at == 10.0
    assert br.allow(st2, now=10.1)[0] and not br.allow(st2, now=10.2)[0]   # exactly 2 probes after re-arm


# ---------------- limiter ----------------

def test_window_decide_values():
    ok, log, retry = window_decide([], 2, 60.0, 5.0)
    assert ok and log == [5.0] and retry == 0.0
    ok, log, retry = window_decide([1.0, 5.0], 2, 60.0, 6.0)
    assert not ok and log == [1.0, 5.0] and retry == pytest.approx(55.0)
    ok, log, retry = window_decide([1.0, 5.0], 2, 60.0, 61.0)     # 1.0 is exactly window old: expired
    assert ok and log == [5.0, 61.0]
