"""Small statistics helpers (stdlib only, seeded so results are reproducible).

- bootstrap_ci:         percentile bootstrap interval for a mean (e.g. a pass rate)
- paired_bootstrap:     interval for the mean of per-item differences (same items, two systems)
- mcnemar_exact:        exact two-sided p-value for paired pass/fail results
- two_proportion_z:     z-test for two independent proportions (used for canary rollbacks)
Why paired: the same cases are run under both systems, so item difficulty cancels out.
Bootstrap intervals are approximate and get unreliable for very small samples.
"""
import math
import random
from collections.abc import Sequence


def mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def bootstrap_ci(values: Sequence[float], n_boot: int = 2000, alpha: float = 0.05,
                 seed: int = 0) -> tuple[float, float]:
    """Percentile bootstrap CI of the mean. Empty input -> (nan, nan)."""
    if not values:
        return float("nan"), float("nan")
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    lo = means[int((alpha / 2) * n_boot)]
    hi = means[min(n_boot - 1, int((1 - alpha / 2) * n_boot))]
    return lo, hi


def paired_bootstrap(a: Sequence[float], b: Sequence[float], n_boot: int = 2000,
                     alpha: float = 0.05, seed: int = 0) -> tuple[float, float, float]:
    """(mean(b-a), lo, hi). a and b are per-item scores for the SAME items, same order."""
    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    diffs = [y - x for x, y in zip(a, b, strict=True)]
    lo, hi = bootstrap_ci(diffs, n_boot, alpha, seed)
    return mean(diffs), lo, hi


def mcnemar_exact(a: Sequence[bool], b: Sequence[bool]) -> float:
    """Two-sided exact p-value on discordant pairs (a pass/b fail vs a fail/b pass)."""
    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    only_a = sum(1 for x, y in zip(a, b, strict=True) if x and not y)
    only_b = sum(1 for x, y in zip(a, b, strict=True) if y and not x)
    n = only_a + only_b
    if n == 0:
        return 1.0
    k = min(only_a, only_b)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def two_proportion_z(x1: int, n1: int, x2: int, n2: int) -> float:
    """z statistic for p1 - p2 (pooled). Positive when group 1 has the higher rate."""
    if n1 == 0 or n2 == 0:
        return 0.0
    p = (x1 + x2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    return 0.0 if se == 0 else (x1 / n1 - x2 / n2) / se


def normal_sf(z: float) -> float:
    """P(Z > z) for a standard normal."""
    return 0.5 * math.erfc(z / math.sqrt(2))
