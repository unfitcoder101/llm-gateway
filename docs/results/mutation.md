# Mutation testing (mutmut) on core/breaker.py, core/limiter.py, core/failover.py

Command: `.venv/bin/mutmut run` (config in pyproject.toml `[tool.mutmut]`), simulated-free: this is a code-quality
measurement, run on the local machine (Python 3.14.6), 2026-12-20, git `f0db47f` (clean tree).
Tests used: the whole `tests/` directory. Score = killed / total, as printed by mutmut. Raw log: `docs/results/mutation-run.log`.

| run | mutants | killed | survived | score |
|---|---|---|---|---|
| Phase 2, first run (before test_failover_details.py) | 367 | 289 | 78 | 78.7% |
| Phase 2, after adding tests/test_failover_details.py | 367 | 346 | 21 | 94.3% |
| Phase 9, code as of Phase 8 (output contracts added, so more mutants) | 392 | 372 | 20 | 94.9% |
| **Phase 9, after tests/test_failover_gaps.py (this file's state)** | **392** | **381** | **11** | **97.2%** |

The Phase 9 first run showed gaps the older score hid: the attempt latency of a bad-output or unexpected-error
call, a duplicate provider name not being remembered, a retry being hedged, cancelling a route before it hedges
(it would raise `AttributeError` instead of `CancelledError`), the retries-denied counter and the default backoff.
`tests/test_failover_gaps.py` pins each of them.

## The 11 survivors, by hand
- Equivalent (cannot change behaviour): `range(retries + 2)` in `route` (the loop always breaks at
  `attempt_no == retries` first); dropping `opened_at` when entering HALF_OPEN or a default `[]` window in
  `BreakerState(OPEN, [], ...)` (the dropped value is never read in those states).
- Counter forms (`result.shed += 1` vs `= 1`, `hedges`, `hedge_wins`): equal unless one request triggers the
  event twice; a test would need several providers and a specific hedge pattern. A real, small gap.
- `continue` -> `break` in backup selection and hedge-result scanning: differ only with 3+ providers in a
  specific skip pattern. A real, small gap.
- `mine = next(..., attempts[0])` fallback variants (3 mutants): only matter when a hedge winner is the backup and
  the primary's attempt is missing. A real, small gap.
Not claimed: that the 11 survivors are all harmless; only the ones labelled equivalent were argued to be.
