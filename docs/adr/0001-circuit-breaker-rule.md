# ADR 0001: Circuit breaker opens on failure ratio over a count window

Status: accepted (implemented in `core/breaker.py`)

## Context
A provider that is down makes every request wait for a timeout, then retry, then fail over.
We want to stop calling it quickly, and probe it again later without a human.

## Options
1. **Consecutive failures** (open after N in a row). Simple, but one success resets it, so a
   provider that fails 80% of the time never opens.
2. **Failure ratio over the last N calls** (chosen). Tolerates a lone error, catches a flaky provider.
3. **Time-window error rate** (e.g. last 30 s). Needs timestamps per call, and low traffic makes
   the ratio noisy.
4. **Latency-based / adaptive** (EWMA, outlier detection). Better, but harder to explain and test.

## Decision
Keep the last 10 results per provider. If at least 5 results exist and at least 50% failed, open for
30 s. Then half-open: allow up to 3 probes; the first success closes it, a failure reopens it.
All numbers are config (`config.py`), not measurements.

## Tradeoffs
- Count-based windows are cheap and deterministic to test, but under very low traffic the window
  holds old results (a stale failure history).
- Only timeouts and 5xx count; 429 uses a separate cooldown and 401/403/400 are not provider health.
- Half-open with several probes can let a few real requests hit a still-broken provider.
