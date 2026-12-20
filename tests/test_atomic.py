"""Sliding window, budgets (take/give_back), set_nx: same behaviour in memory and real Redis."""
import asyncio

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from core.health import MemoryStore
from core.metrics import Metrics
from core.safety import rate_limit_wait
from core.state import FallbackStore, make_redis_client


@pytest.fixture(params=["memory", "redis"])
async def store(request):
    if request.param == "memory":
        yield MemoryStore()
        return
    srv = request.getfixturevalue("redis_server")
    s = FallbackStore(make_redis_client(srv.url, 0.5), Metrics(), timeout_s=0.5)
    yield s
    await s.close()


async def test_sliding_window_blocks_the_0059_0100_burst(store):
    """A fixed minute counter would allow 3 at 00:59 AND 3 at 01:00. A sliding window must not."""
    limit = 3
    t0 = 59.0
    results = [await store.sliding_window("k1", limit, 60.0, t0 + i * 0.1) for i in range(3)]
    assert all(ok for ok, _ in results)
    # 1.0 s later the clock rolls into the next minute, but the window still holds 3 hits:
    ok, retry = await store.sliding_window("k1", limit, 60.0, 60.0)
    assert not ok and 58.0 < retry < 60.0
    # after the oldest hit ages out exactly one slot frees up
    assert (await store.sliding_window("k1", limit, 60.0, 59.0 + 60.0))[0]
    assert not (await store.sliding_window("k1", limit, 60.0, 59.0 + 60.05))[0]


async def test_rate_limit_wait_returns_whole_seconds(store):
    assert await rate_limit_wait(store, "ip1", 1, 100.0) is None
    wait = await rate_limit_wait(store, "ip1", 1, 101.0)
    assert wait == 60 - 1 == 59


async def test_take_is_all_or_nothing_and_give_back_refunds(store):
    assert await store.take("b", 60, 100, 60) == (True, 60)
    assert await store.take("b", 50, 100, 60) == (False, 60)      # would exceed: nothing taken
    assert await store.take("b", 40, 100, 60) == (True, 100)
    assert await store.give_back("b", 70) == 30
    assert await store.give_back("b", 500) == 0                    # never negative
    assert await store.take("nolimit", 10**9, 0, 60) == (True, 10**9)  # limit 0 = unlimited


async def test_set_nx_has_exactly_one_winner(store):
    wins = await asyncio.gather(*[store.set_nx("claim", {"by": i}, 30) for i in range(20)])
    assert sum(wins) == 1
    await store.delete("claim")
    assert await store.set_nx("claim", 1, 30)


async def test_concurrent_takes_never_overspend(store):
    """50 concurrent reservations of 10 against a limit of 200: exactly 20 may succeed."""
    res = await asyncio.gather(*[store.take("race", 10, 200, 60) for _ in range(50)])
    assert sum(ok for ok, _ in res) == 20
    assert max(used for _, used in res) == 200


async def test_concurrent_window_never_exceeds_limit(store):
    res = await asyncio.gather(*[store.sliding_window("race2", 7, 60.0, 1000.0) for _ in range(40)])
    assert sum(ok for ok, _ in res) == 7


@settings(max_examples=60, deadline=None)
@given(st.lists(st.floats(0, 200), min_size=1, max_size=60), st.integers(1, 6),
       st.floats(1, 30))
async def test_property_no_window_ever_holds_more_than_limit(times, limit, window):
    """For ANY arrival pattern, accepted events in every `window` span never exceed `limit`."""
    s = MemoryStore()
    accepted = []
    for t in sorted(times):
        ok, _ = await s.sliding_window("p", limit, window, t)
        if ok:
            accepted.append(t)
    for t in accepted:
        in_window = [a for a in accepted if t - window < a <= t]
        assert len(in_window) <= limit


@settings(max_examples=60, deadline=None)
@given(st.lists(st.tuples(st.sampled_from(["take", "back"]), st.integers(1, 50)), max_size=40),
       st.integers(1, 200))
async def test_property_budget_used_stays_between_zero_and_limit(ops, limit):
    s = MemoryStore()
    used = 0
    for kind, n in ops:
        if kind == "take":
            ok, used = await s.take("bud", n, limit, 60)
        else:
            used = await s.give_back("bud", n)
        assert 0 <= used <= limit


async def test_redis_outage_falls_back_to_per_process_memory(redis_server):
    """Documented loss: while Redis is down each process limits alone."""
    s = FallbackStore(make_redis_client(redis_server.url, 0.2), Metrics(), timeout_s=0.2, retry_s=60)
    assert (await s.sliding_window("o", 1, 60, 10.0))[0]
    redis_server.stop()
    # memory fallback starts from an EMPTY window: the earlier hit is forgotten
    assert (await s.sliding_window("o", 1, 60, 11.0))[0]
    assert s.backend == "memory"
    await s.close()


def test_limit_zero_refuses_instead_of_crashing():
    """Found while writing exercises/limiter: an empty window with limit 0 used to raise IndexError."""
    from core.limiter import window_decide
    assert window_decide([], 0, 60.0, 5.0) == (False, [], 60.0)
