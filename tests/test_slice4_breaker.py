"""Slice 4: circuit breaker per provider."""
from core.breaker import CLOSED, HALF_OPEN, OPEN, Breaker, BreakerState
from core.errors import ProviderError, RATE_LIMITED, SERVER_ERROR
from core.failover import route
from core.health import HealthGate, MemoryStore
from tests.conftest import BODY, FakeProvider

B = Breaker(window=10, min_samples=5, failure_ratio=0.5, open_s=30, half_open_probes=3)


def feed(st, outcomes, now=0.0):
    for ok in outcomes:
        st = B.record(st, ok, now)
    return st


def test_starts_closed_and_allows():
    allowed, st = B.allow(BreakerState(), 0)
    assert allowed and st.state == CLOSED


def test_needs_min_samples_before_opening():
    st = feed(BreakerState(), [False] * 4)
    assert st.state == CLOSED
    st = B.record(st, False, 0)
    assert st.state == OPEN


def test_opens_at_50_percent_of_last_10():
    st = feed(BreakerState(), [True] * 6 + [False] * 4)
    assert st.state == CLOSED          # 4/10 = 40%
    st = B.record(st, False, 0)        # window now 5 ok + 5 fail = 50%
    assert st.state == OPEN


def test_window_only_keeps_last_10():
    st = feed(BreakerState(), [True] * 6 + [False] * 4 + [True] * 10)
    assert st.state == CLOSED and len(st.window) == 10 and sum(st.window) == 0


def test_open_denies_until_cooldown_then_half_open_limits_probes():
    st = feed(BreakerState(), [False] * 5, now=100)
    allowed, st = B.allow(st, 129.9)
    assert not allowed and st.state == OPEN
    assert B.cooldown_left(st, 110) == 20

    results = []
    for _ in range(4):
        allowed, st = B.allow(st, 130)
        results.append(allowed)
    assert st.state == HALF_OPEN
    assert results == [True, True, True, False]  # max 3 probes


def test_probe_success_closes_and_resets_window():
    st = feed(BreakerState(), [False] * 5, now=0)
    _, st = B.allow(st, 30)
    st = B.record(st, True, 31)
    assert st.state == CLOSED and st.window == []


def test_probe_failure_reopens_with_fresh_timer():
    st = feed(BreakerState(), [False] * 5, now=0)
    _, st = B.allow(st, 30)
    st = B.record(st, False, 31)
    assert st.state == OPEN and st.opened_at == 31
    assert not B.allow(st, 60)[0] and B.allow(st, 61)[0]


def test_lost_probes_do_not_wedge_half_open():
    st = feed(BreakerState(), [False] * 5, now=0)
    for _ in range(3):
        _, st = B.allow(st, 30)       # 3 probes admitted, results never come back
    assert not B.allow(st, 31)[0]
    assert B.allow(st, 61)[0]          # after another open_s, probes are re-armed


def test_state_round_trips_through_dict():
    st = feed(BreakerState(), [False, True, False])
    assert BreakerState.from_dict(st.to_dict()) == st


# ---- gate + failover together ----

def make_gate(now):
    return HealthGate(MemoryStore(), B, clock=lambda: now[0])


async def test_rate_limit_does_not_count_against_breaker():
    now = [0.0]
    gate = make_gate(now)
    for _ in range(10):
        await gate.record("p1", RATE_LIMITED, 0)
    snap = await gate.snapshot(["p1"])
    assert snap["p1"]["breaker"] == CLOSED


async def test_breaker_opens_skips_then_closes_after_recovery():
    now = [1000.0]
    gate = make_gate(now)
    p1 = FakeProvider("p1", [ProviderError("p1", SERVER_ERROR, 500)] * 6)
    p2 = FakeProvider("p2", ["b"] * 50)

    # 3 requests, each tries p1 twice (1 retry) -> 6 failures -> breaker opens
    for _ in range(3):
        res = await route([p1, p2], BODY, gate=gate, retries=1, backoff_base_s=0)
        assert res.provider == "p2"
    snap = await gate.snapshot(["p1"])
    assert snap["p1"]["breaker"] == OPEN
    assert snap["p1"]["cooldown_left_s"] == 30

    # while open, p1 is not called at all
    calls = p1.calls
    res = await route([p1, p2], BODY, gate=gate, backoff_base_s=0)
    assert p1.calls == calls and res.attempts[0].outcome == "skipped_breaker_open"

    # 30s later p1 has recovered: probe succeeds, breaker closes, p1 serves again
    now[0] += 30
    res = await route([p1, p2], BODY, gate=gate, backoff_base_s=0)
    assert res.provider == "p1"
    assert (await gate.snapshot(["p1"]))["p1"]["breaker"] == CLOSED


# ---- trip rule pinned to SPEC.md: >= 50% failures of the last 10, min 5 samples ----

def test_four_failures_alone_never_trip():
    assert feed(BreakerState(), [False] * 4).state == CLOSED


def test_one_success_then_four_failures_trips():
    # 5 samples (success counts as a sample), 4/5 = 80% >= 50% -> OPEN.
    assert feed(BreakerState(), [True] + [False] * 4).state == OPEN


def test_exactly_fifty_percent_trips_but_just_below_does_not():
    assert feed(BreakerState(), [True, True, True, False, False]).state == CLOSED   # 40%
    assert feed(BreakerState(), [True] * 5 + [False] * 4).state == CLOSED          # 4/9
    assert feed(BreakerState(), [True] * 5 + [False] * 5).state == OPEN            # 5/10


async def test_yesterdays_sequence_groq_ok_then_two_failed_requests():
    """One good Groq request, then chaos fail: each request = 1 call + 1 retry.
    After the 2nd failed request the window is [ok, F, F, F, F] -> 5 samples, 80% -> OPEN.
    So 'tripped after 4 failed attempts' is the SPEC rule working, not a bug."""
    now = [0.0]
    gate = make_gate(now)
    groq = FakeProvider("groq", ["ok"] + [ProviderError("groq", SERVER_ERROR, 503)] * 4)
    gemini = FakeProvider("gemini", ["g"] * 5)
    await route([groq, gemini], BODY, gate=gate, backoff_base_s=0)
    await route([groq, gemini], BODY, gate=gate, backoff_base_s=0)
    assert (await gate.snapshot(["groq"]))["groq"]["breaker"] == CLOSED  # 1 ok + 2 fails
    await route([groq, gemini], BODY, gate=gate, backoff_base_s=0)
    assert groq.calls == 5
    assert (await gate.snapshot(["groq"]))["groq"]["breaker"] == OPEN
