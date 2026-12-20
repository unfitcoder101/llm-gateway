import pytest

from exercises._target import target

m = target("exercises.breaker.my_breaker", "core.breaker")
CLOSED, OPEN, HALF_OPEN, Breaker, BreakerState = m.CLOSED, m.OPEN, m.HALF_OPEN, m.Breaker, m.BreakerState


def feed(b, st, results, now=0.0):
    for ok in results:
        st = b.record(st, ok, now)
    return st


def test_constants_and_defaults():
    assert (CLOSED, OPEN, HALF_OPEN) == ("closed", "open", "half_open")
    st = BreakerState()
    assert st.state == CLOSED and st.window == [] and st.probes == 0 and st.opened_at == 0.0
    b = Breaker()
    assert (b.window, b.min_samples, b.failure_ratio, b.open_s, b.half_open_probes) == (10, 5, 0.5, 30.0, 3)


def test_starts_closed_and_allows():
    ok, st = Breaker().allow(BreakerState(), 0.0)
    assert ok and st.state == CLOSED


def test_four_failures_alone_never_trip():
    st = feed(Breaker(), BreakerState(), [False] * 4)
    assert st.state == CLOSED and st.window == [1, 1, 1, 1]


def test_fifth_failure_trips_and_clears_the_window():
    st = feed(Breaker(), BreakerState(), [False] * 5, now=100.0)
    assert st.state == OPEN and st.opened_at == 100.0 and st.window == []


def test_exactly_fifty_percent_trips_but_just_below_does_not():
    assert feed(Breaker(), BreakerState(), [True, False] * 3).state == OPEN          # 3 of 6
    assert feed(Breaker(), BreakerState(), [True, True, False, False, True, True, False]).state == CLOSED  # 3 of 7


def test_window_only_keeps_the_last_10():
    st = feed(Breaker(), BreakerState(), [True] * 16)
    assert st.state == CLOSED and st.window == [0] * 10


def test_old_failures_age_out_of_the_ratio():
    b = Breaker()
    st = feed(b, BreakerState(), [True] * 6 + [False] * 4)       # 4 failures of 10: still closed
    assert st.state == CLOSED and sum(st.window) == 4
    st = feed(b, st, [True] * 8)                                 # the failures slide out of the last 10
    assert st.state == CLOSED and sum(st.window) == 2


def open_state(b, now=0.0):
    return feed(b, BreakerState(), [False] * 5, now)


def test_open_denies_until_cooldown_then_half_open_limits_probes():
    b = Breaker(open_s=30.0, half_open_probes=3)
    st = open_state(b, now=0.0)
    ok, st = b.allow(st, 29.9)
    assert not ok and st.state == OPEN
    ok, st = b.allow(st, 30.0)
    assert ok and st.state == HALF_OPEN and st.probes == 1 and st.half_open_at == 30.0
    ok2, st = b.allow(st, 30.1)
    ok3, st = b.allow(st, 30.2)
    ok4, st = b.allow(st, 30.3)
    assert (ok2, ok3, ok4) == (True, True, False)


def test_probe_success_closes_and_resets_the_window():
    b = Breaker()
    st = open_state(b)
    _, st = b.allow(st, 31.0)
    st = b.record(st, True, 31.1)
    assert st == BreakerState() and st.window == []


def test_probe_failure_reopens_with_a_fresh_timer():
    b = Breaker()
    st = open_state(b, now=0.0)
    _, st = b.allow(st, 31.0)
    st = b.record(st, False, 31.5)
    assert st.state == OPEN and st.opened_at == 31.5
    ok, st = b.allow(st, 40.0)                           # only 8.5 s since reopening
    assert not ok


def test_late_result_while_open_is_ignored():
    b = Breaker()
    st = open_state(b)
    assert b.record(st, True, 1.0) == st and b.record(st, False, 1.0) == st


def test_lost_probes_do_not_wedge_half_open_forever():
    b = Breaker(open_s=30.0, half_open_probes=2)
    st = open_state(b)
    _, st = b.allow(st, 30.0)
    _, st = b.allow(st, 30.0)
    ok, st = b.allow(st, 40.0)
    assert not ok                                        # probes out, nobody reported, not yet 30 s
    ok, st = b.allow(st, 60.0)
    assert ok and st.state == HALF_OPEN and st.probes == 1 and st.half_open_at == 60.0


def test_cooldown_left():
    b = Breaker(open_s=30.0)
    st = open_state(b, now=10.0)
    assert b.cooldown_left(st, 10.0) == 30.0
    assert b.cooldown_left(st, 25.04) == 15.0            # rounded to one decimal
    assert b.cooldown_left(st, 500.0) == 0.0             # never negative
    assert b.cooldown_left(BreakerState(), 0.0) == 0.0


def test_state_round_trips_through_a_dict_and_none_means_fresh():
    st = BreakerState(OPEN, [1, 0], 5.0, 6.0, 2)
    assert BreakerState.from_dict(st.to_dict()) == st
    assert BreakerState.from_dict(None) == BreakerState()
    assert isinstance(st.to_dict(), dict)


def test_record_does_not_share_the_window_list_between_states():
    b = Breaker()
    a = b.record(BreakerState(), False, 0.0)
    c = b.record(a, False, 0.0)
    assert a.window == [1] and c.window == [1, 1]
    assert BreakerState().window is not BreakerState().window


@pytest.mark.parametrize("ratio,fails,total,opens", [(0.5, 5, 10, True), (0.5, 4, 10, False), (0.8, 8, 10, True), (0.8, 7, 10, False)])
def test_ratio_setting_is_respected(ratio, fails, total, opens):
    b = Breaker(failure_ratio=ratio)
    # failures first, then successes, then check the state after the last record
    st = feed(b, BreakerState(), [True] * (total - fails) + [False] * fails)
    # a breaker may open earlier on the way; with successes first it can only open at the very end
    assert (st.state == OPEN) == opens
