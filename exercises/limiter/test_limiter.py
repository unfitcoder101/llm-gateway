import pytest

from exercises._target import target

window_decide = target("exercises.limiter.my_limiter", "core.limiter").window_decide


def test_accepts_until_the_limit_then_refuses():
    log = []
    for t in (0.0, 1.0, 2.0):
        ok, log, retry = window_decide(log, 3, 60, t)
        assert ok and retry == 0.0
    ok, log2, retry = window_decide(log, 3, 60, 3.0)
    assert not ok and log2 == [0.0, 1.0, 2.0]          # the refused event is not recorded
    assert retry == pytest.approx(57.0)                  # oldest (0.0) leaves at 60.0


def test_old_events_expire_and_free_a_slot():
    ok, log, _ = window_decide([0.0, 1.0], 2, 60, 59.9)
    assert not ok
    ok, log, retry = window_decide([0.0, 1.0], 2, 60, 60.5)
    assert ok and log == [1.0, 60.5] and retry == 0.0


def test_boundary_event_exactly_window_old_is_already_out():
    ok, log, _ = window_decide([0.0], 1, 60, 60.0)
    assert ok and log == [60.0]
    ok, log, retry = window_decide([0.0], 1, 60, 59.999)
    assert not ok and retry == pytest.approx(0.001, abs=1e-6)


def test_the_0059_0100_burst_is_blocked():
    log = []
    for i in range(30):                                  # 30 requests at 00:59
        ok, log, _ = window_decide(log, 30, 60, 59.0 + i * 0.001)
        assert ok
    ok, log, retry = window_decide(log, 30, 60, 60.0)    # more at 01:00: a fixed window would reset here
    assert not ok and retry > 58


def test_does_not_mutate_the_input():
    log = [0.0, 1.0]
    window_decide(log, 5, 60, 2.0)
    window_decide(log, 2, 60, 2.0)
    window_decide(log, 5, 60, 500.0)
    assert log == [0.0, 1.0]


def test_limit_zero_refuses_everything():
    ok, log, retry = window_decide([], 0, 60, 5.0)
    assert not ok and log == [] and retry == 60


def test_empty_log_and_expired_log():
    assert window_decide([], 1, 10, 100.0) == (True, [100.0], 0.0)
    ok, log, _ = window_decide([1.0, 2.0, 3.0], 3, 10, 100.0)
    assert ok and log == [100.0]
