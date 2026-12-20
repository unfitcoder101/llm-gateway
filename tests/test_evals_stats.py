import math

from hypothesis import given, settings
from hypothesis import strategies as st

from evals.stats import bootstrap_ci, mcnemar_exact, mean, normal_sf, paired_bootstrap, two_proportion_z


def test_ci_is_reproducible_with_a_seed():
    xs = [1, 0, 1, 1, 0, 1, 1, 1, 0, 1]
    assert bootstrap_ci(xs, seed=3) == bootstrap_ci(xs, seed=3)


def test_ci_of_constant_sample_is_a_point():
    assert bootstrap_ci([1.0] * 20) == (1.0, 1.0)


@settings(max_examples=40, deadline=None)
@given(st.lists(st.integers(0, 1), min_size=5, max_size=60))
def test_ci_brackets_the_mean_and_stays_in_unit_interval(xs):
    lo, hi = bootstrap_ci(xs, n_boot=300)
    assert 0 <= lo <= hi <= 1
    assert lo <= mean(xs) + 1e-9 and mean(xs) - 1e-9 <= hi


def test_paired_bootstrap_detects_a_consistent_drop():
    a = [1] * 40
    b = [1] * 20 + [0] * 20
    d, lo, hi = paired_bootstrap(a, b)
    assert d == -0.5 and hi < 0


def test_paired_bootstrap_no_difference_includes_zero():
    a = [1, 0] * 20
    d, lo, hi = paired_bootstrap(a, a)
    assert d == 0 and lo <= 0 <= hi


def test_mcnemar_known_values():
    assert mcnemar_exact([True] * 10, [True] * 10) == 1.0
    # 10 discordant pairs all one way: p = 2 * (1/2^10)
    assert math.isclose(mcnemar_exact([True] * 10, [False] * 10), 2 / 1024)
    # 5 vs 5 is as balanced as it gets
    a = [True] * 5 + [False] * 5
    b = [False] * 5 + [True] * 5
    assert mcnemar_exact(a, b) == 1.0


def test_two_proportion_z_sign_and_sf():
    z = two_proportion_z(90, 100, 60, 100)
    assert z > 4 and normal_sf(z) < 0.001
    assert two_proportion_z(5, 10, 5, 10) == 0.0
