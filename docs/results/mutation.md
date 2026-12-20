# Mutation testing (mutmut) on core/breaker.py, core/limiter.py, core/failover.py

> **STALE after Phase 8**: `core/failover.py` and `core/limiter.py` changed (output contracts, limit-zero fix) after this run (git fd63fff). The score was NOT re-measured. Re-run the command in this file before quoting it.

Command: `.venv/bin/mutmut run` (config in pyproject.toml `[tool.mutmut]`), local machine, 2026-12-21, base git SHA fd63fff (+ uncommitted tests/test_failover_details.py).
Tests used: the whole tests/ directory.

| run | mutants | killed | survived | score |
|---|---|---|---|---|
| first run (before test_failover_details.py) | 367 | 289 | 78 | 78.7% |
| after adding tests/test_failover_details.py | 367 | 346 | 21 | 94.3% |

The first run showed real gaps: attempt latency/provider fields, hedge/shed counters, breaker cooldown
arithmetic and half-open re-arming were not pinned by any assertion. The new tests close them.

## The 21 survivors, by hand
- Equivalent or near-equivalent (cannot change behaviour): dropping a default constructor argument
  (`BreakerState(OPEN, [], ...)` vs `BreakerState(OPEN, ...)` because the default is `[]`); changing the default
  `backoff_base_s` (tests always pass it); `second = ""` in a variable that is only read after being
  reassigned.
- Counter forms (`result.shed += 1` vs `= 1`, `hedges`, `hedge_wins`, `retries_denied`): equal unless the same
  request triggers the event twice; no test does that yet. These are real, small gaps.
- A few `continue` -> `break` mutants in provider scanning that need 3+ providers with specific skip patterns.
Not claimed: that the remaining 5.7% are all equivalent. Score = killed / total, as printed by mutmut.
