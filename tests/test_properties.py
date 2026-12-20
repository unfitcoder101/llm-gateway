"""Hypothesis property tests for the breaker and idempotency (limiter/budget properties live in
tests/test_atomic.py)."""
from hypothesis import given, settings
from hypothesis import strategies as st

from core.breaker import CLOSED, HALF_OPEN, OPEN, Breaker, BreakerState
from core.health import MemoryStore
from core.idempotency import Idempotency

events = st.lists(st.tuples(st.sampled_from(["ok", "fail", "allow"]), st.floats(0, 5)), max_size=80)


@settings(max_examples=100, deadline=None)
@given(events, st.integers(1, 12), st.integers(1, 12), st.floats(0.1, 1.0))
def test_breaker_invariants_hold_for_any_event_sequence(evs, window, min_samples, ratio):
    br = Breaker(window=window, min_samples=min_samples, failure_ratio=ratio, open_s=10, half_open_probes=2)
    st_, now = BreakerState(), 0.0
    for kind, dt in evs:
        now += dt
        if kind == "allow":
            allowed, st_ = br.allow(st_, now)
            if st_.state == OPEN:
                assert not allowed                      # an open breaker never lets a call through
        else:
            st_ = br.record(st_, kind == "ok", now)
        assert st_.state in (CLOSED, OPEN, HALF_OPEN)
        assert len(st_.window) <= window                # history never exceeds the window
        assert st_.probes <= 2                          # never more probes than configured
        assert br.cooldown_left(st_, now) >= 0


@settings(max_examples=60, deadline=None)
@given(st.lists(st.booleans(), min_size=1, max_size=30))
def test_breaker_with_only_successes_never_opens(oks):
    br = Breaker()
    s = BreakerState()
    for _ in oks:
        s = br.record(s, True, 0.0)
    assert s.state == CLOSED


@settings(max_examples=50, deadline=None)
@given(st.lists(st.tuples(st.sampled_from(["k1", "k2", "k3"]), st.sampled_from(["a", "b"])), min_size=1, max_size=25))
async def test_idempotency_one_body_per_key_and_replay_is_stable(calls):
    idem = Idempotency(MemoryStore(), wait_s=0.0, poll_s=0.0)
    first_body: dict[str, str] = {}
    for key, content in calls:
        body = {"m": content}
        claim = await idem.claim("t", key, body)
        if key not in first_body:
            assert claim.kind == "owner"
            first_body[key] = content
            await idem.finish(claim, body, {"saved": content})
        elif first_body[key] == content:
            assert claim.kind == "replay" and claim.response == {"saved": content}
        else:
            assert claim.kind == "conflict"
