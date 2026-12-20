"""Concurrency limits + load shedding, retry budget, hedging, coalescing, idempotency, budgets.
All under concurrent execution (asyncio) as well as sequentially."""
import asyncio
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from core.breaker import Breaker
from core.budget import BudgetDenied, BudgetManager, Reservation
from core.coalesce import Coalescer
from core.errors import SERVER_ERROR, ProviderError
from core.failover import HEDGE_CANCELLED, route
from core.health import HealthGate, MemoryStore
from core.idempotency import Idempotency
from core.protect import ConcurrencyLimiter, HedgeBudget, RetryBudget

BODY = {"messages": [{"role": "user", "content": "hi"}]}


class Slow:
    """Provider that takes `delay` seconds; records starts, finishes and cancellations."""
    is_real = False

    def __init__(self, name, delay=0.0, fail=False):
        self.name, self.delay, self.fail = name, delay, fail
        self.started = self.finished = self.cancelled = 0

    async def chat(self, body):
        self.started += 1
        try:
            await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        self.finished += 1
        if self.fail:
            raise ProviderError(self.name, SERVER_ERROR, 503)
        return {"choices": [{"message": {"content": self.name}}]}


def gate():
    return HealthGate(MemoryStore(), Breaker(10, 5, 0.5, 30, 3))


# ---------------- concurrency limit + shedding ----------------

async def test_full_provider_is_shed_and_traffic_fails_over():
    a, b = Slow("a", 0.05), Slow("b", 0.0)
    lim = ConcurrencyLimiter(max_per_provider=2)
    results = await asyncio.gather(*[route([a, b], BODY, limiter=lim, retries=0) for _ in range(6)])
    served = [r.provider for r in results]
    # limit is per provider: a takes 2, b takes 2, the other 2 requests are shed (nobody has room)
    assert served.count("a") == 2 and served.count("b") == 2 and served.count(None) == 2
    assert all(r.all_shed for r in results if r.provider is None)
    assert lim.inflight == {"a": 0, "b": 0}                    # every slot returned


async def test_all_full_means_shed_503_signal():
    a = Slow("a", 0.05)
    lim = ConcurrencyLimiter(1)
    r1, r2 = await asyncio.gather(route([a], BODY, limiter=lim), route([a], BODY, limiter=lim))
    shed = [r for r in (r1, r2) if r.provider is None]
    assert len(shed) == 1 and shed[0].all_shed and shed[0].shed == 1


async def test_slot_is_released_when_the_call_is_cancelled():
    a = Slow("a", 5)
    lim = ConcurrencyLimiter(1)
    t = asyncio.create_task(route([a], BODY, limiter=lim, call_timeout_s=10))
    await asyncio.sleep(0.02)
    assert lim.inflight["a"] == 1
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    assert lim.inflight["a"] == 0 and a.cancelled == 1


@settings(max_examples=30, deadline=None)
@given(st.integers(1, 5), st.integers(1, 25))
async def test_property_inflight_never_exceeds_limit(limit, n):
    peak = 0
    lim = ConcurrencyLimiter(limit)

    class Watch(Slow):
        async def chat(self, body):
            nonlocal peak
            peak = max(peak, lim.inflight["w"])
            return await super().chat(body)

    w = Watch("w", 0.001)
    await asyncio.gather(*[route([w], BODY, limiter=lim, retries=0) for _ in range(n)])
    assert peak <= limit and lim.inflight["w"] == 0


# ---------------- retry budget ----------------

async def test_retry_budget_stops_a_retry_storm():
    p = Slow("p", 0, fail=True)
    budget = RetryBudget(ratio=0.1, cap=3, start=3)
    slept = []

    async def nosleep(d):
        slept.append(d)
    for _ in range(40):
        await route([p], BODY, retries=3, retry_budget=budget, sleep=nosleep)
    # without a budget: 40 requests x 4 calls = 160. With it: 40 first calls + ~3 start + 40*0.1 earned.
    assert p.started <= 40 + 3 + 4 + 1
    assert budget.denied > 0


async def test_without_budget_retries_multiply_load():
    p = Slow("p", 0, fail=True)

    async def nosleep(d):
        pass
    for _ in range(10):
        await route([p], BODY, retries=3, sleep=nosleep)
    assert p.started == 40


# ---------------- hedging ----------------

async def test_hedge_wins_and_loser_is_cancelled():
    slow, fast = Slow("slow", 1.0), Slow("fast", 0.01)
    budget = HedgeBudget(ratio=0.0, cap=5, start=5)
    t0 = time.perf_counter()
    r = await route([slow, fast], BODY, hedge_after_s=0.05, hedge_budget=budget, gate=gate())
    assert r.provider == "fast" and time.perf_counter() - t0 < 0.5
    assert (r.hedges, r.hedge_wins) == (1, 1)
    assert slow.cancelled == 1 and slow.finished == 0           # the losing call was really cancelled
    assert [a.outcome for a in r.attempts] == ["ok", HEDGE_CANCELLED]


async def test_no_hedge_when_primary_is_fast_enough():
    a, b = Slow("a", 0.01), Slow("b", 0.0)
    r = await route([a, b], BODY, hedge_after_s=0.2, hedge_budget=HedgeBudget(0, 5, 5))
    assert r.provider == "a" and r.hedges == 0 and b.started == 0


async def test_hedge_budget_caps_speculative_calls():
    slow, fast = Slow("slow", 0.1), Slow("fast", 0.0)
    budget = HedgeBudget(ratio=0.0, cap=2, start=2)
    rs = [await route([slow, fast], BODY, hedge_after_s=0.01, hedge_budget=budget) for _ in range(5)]
    assert sum(r.hedges for r in rs) == 2 and budget.denied >= 1
    assert all(r.provider in ("slow", "fast") for r in rs)      # denied hedges still get an answer


async def test_primary_wins_the_race_cancels_backup():
    primary, backup = Slow("p", 0.06), Slow("b", 1.0)
    r = await route([primary, backup], BODY, hedge_after_s=0.02, hedge_budget=HedgeBudget(0, 5, 5))
    assert r.provider == "p" and r.hedge_wins == 0 and backup.cancelled == 1


async def test_hedge_both_fail_moves_on_without_calling_backup_twice():
    a, b, c = Slow("a", 0.05, fail=True), Slow("b", 0.0, fail=True), Slow("c", 0.0)
    r = await route([a, b, c], BODY, hedge_after_s=0.01, retries=0,
                    hedge_budget=HedgeBudget(0, 5, 5), gate=gate())
    assert r.provider == "c" and b.started == 1 and a.started == 1


# ---------------- coalescing ----------------

async def test_identical_inflight_requests_share_one_call():
    calls = 0

    async def work():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return "answer"
    co = Coalescer()
    res = await asyncio.gather(*[co.run("k", work) for _ in range(10)])
    assert calls == 1 and [r for r, _ in res] == ["answer"] * 10
    assert sum(f for _, f in res) == 9 and co.shared == 9


async def test_one_client_leaving_does_not_cancel_the_shared_call():
    done = asyncio.Event()

    async def work():
        await asyncio.sleep(0.05)
        done.set()
        return 1
    co = Coalescer()
    t1 = asyncio.create_task(co.run("k", work))
    t2 = asyncio.create_task(co.run("k", work))
    await asyncio.sleep(0.01)
    t1.cancel()
    assert (await t2)[0] == 1 and done.is_set()


async def test_last_client_leaving_cancels_the_work():
    cancelled = asyncio.Event()

    async def work():
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            cancelled.set()
            raise
    co = Coalescer()
    t = asyncio.create_task(co.run("k", work))
    await asyncio.sleep(0.01)
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    await asyncio.wait_for(cancelled.wait(), 1)


# ---------------- idempotency ----------------

async def test_same_key_same_body_replays_and_other_body_is_a_conflict():
    idem = Idempotency(MemoryStore())
    c1 = await idem.claim("t", "k1", BODY)
    assert c1.kind == "owner"
    await idem.finish(c1, BODY, {"status": 200, "body": {"x": 1}})
    c2 = await idem.claim("t", "k1", BODY)
    assert c2.kind == "replay" and c2.response["body"] == {"x": 1}
    assert (await idem.claim("t", "k1", {"messages": []})).kind == "conflict"
    assert (await idem.claim("other-tenant", "k1", BODY)).kind == "owner"   # keys are per tenant


async def test_concurrent_duplicates_run_the_work_once():
    idem = Idempotency(MemoryStore(), poll_s=0.005)
    runs = 0

    async def request():
        nonlocal runs
        c = await idem.claim("t", "dup", BODY)
        if c.kind == "owner":
            runs += 1
            await asyncio.sleep(0.05)
            await idem.finish(c, BODY, {"status": 200, "n": runs})
            return {"n": runs}
        return c.response
    out = await asyncio.gather(*[request() for _ in range(15)])
    assert runs == 1 and all(o["n"] == 1 for o in out)


async def test_failed_owner_releases_the_key_so_a_retry_can_run():
    idem = Idempotency(MemoryStore(), poll_s=0.005)
    c = await idem.claim("t", "k", BODY)
    await idem.abandon(c)
    assert (await idem.claim("t", "k", BODY)).kind == "owner"


async def test_waiter_times_out_with_in_progress():
    idem = Idempotency(MemoryStore(), wait_s=0.03, poll_s=0.01)
    await idem.claim("t", "slow", BODY)
    assert (await idem.claim("t", "slow", BODY)).kind == "in_progress"


# ---------------- budgets ----------------

async def test_budget_denies_over_limit_and_reports_remaining():
    bm = BudgetManager(MemoryStore(), daily_tokens=1000, daily_usd=1.0)
    r1 = await bm.reserve("t", 600, 0.2, now=100)
    assert isinstance(r1, Reservation)
    denied = await bm.reserve("t", 500, 0.1, now=100)
    assert isinstance(denied, BudgetDenied) and denied.reason == "tokens" and denied.tokens_left == 400
    await bm.settle(r1, 100, 0.01)                         # actual use was much smaller
    assert await bm.remaining("t", 100) == (900, 0.99)
    assert isinstance(await bm.reserve("t", 500, 0.1, now=100), Reservation)


async def test_usd_denial_refunds_the_token_reservation():
    bm = BudgetManager(MemoryStore(), daily_tokens=1000, daily_usd=0.5)
    denied = await bm.reserve("t", 100, 0.9, now=0)
    assert isinstance(denied, BudgetDenied) and denied.reason == "usd"
    assert (await bm.remaining("t", 0))[0] == 1000          # tokens were given back


async def test_budget_resets_next_day_and_tenants_are_independent():
    bm = BudgetManager(MemoryStore(), daily_tokens=100)
    assert isinstance(await bm.reserve("a", 100, 0, now=0), Reservation)
    assert isinstance(await bm.reserve("a", 1, 0, now=1), BudgetDenied)
    assert isinstance(await bm.reserve("b", 100, 0, now=1), Reservation)
    assert isinstance(await bm.reserve("a", 100, 0, now=86_401), Reservation)


async def test_concurrent_requests_cannot_overspend_a_budget():
    bm = BudgetManager(MemoryStore(), daily_tokens=1000)
    res = await asyncio.gather(*[bm.reserve("t", 100, 0, now=0) for _ in range(40)])
    assert sum(isinstance(r, Reservation) for r in res) == 10
    assert (await bm.remaining("t", 0))[0] == 0


@settings(max_examples=40, deadline=None)
@given(st.lists(st.tuples(st.integers(1, 300), st.integers(0, 300)), min_size=1, max_size=30),
       st.integers(100, 2000))
async def test_property_used_never_exceeds_limit_after_settle(reqs, limit):
    bm = BudgetManager(MemoryStore(), daily_tokens=limit)
    for reserve_n, actual in reqs:
        r = await bm.reserve("t", reserve_n, 0, now=0)
        if isinstance(r, Reservation):
            await bm.settle(r, min(actual, reserve_n), 0)   # real use never exceeds what was reserved
        left = (await bm.remaining("t", 0))[0]
        assert 0 <= left <= limit
