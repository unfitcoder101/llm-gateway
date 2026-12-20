# Exercise 3: circuit breaker (pure logic, no clock, no I/O)

A breaker stops calling a provider that keeps failing, then carefully tests it again. Every method takes `now`
(seconds) so time is just a number you pass in.

Names to export from `my_breaker.py`: constants `CLOSED = "closed"`, `OPEN = "open"`, `HALF_OPEN = "half_open"`,
a dataclass `BreakerState` and a dataclass `Breaker`.

## BreakerState (a plain record; make `BreakerState()` mean "closed, nothing recorded")
Fields (with these defaults): `state="closed"`, `window=[]` (list of ints, 1 = failure, 0 = success),
`opened_at=0.0`, `half_open_at=0.0`, `probes=0`. Methods `to_dict()` and classmethod `from_dict(d)`
(`from_dict(None)` gives a fresh closed state; `from_dict(s.to_dict()) == s`) so the state can live in Redis.

## Breaker (settings, with defaults)
`window=10`, `min_samples=5`, `failure_ratio=0.5`, `open_s=30.0`, `half_open_probes=3`.

### `record(st, success, now) -> new state`  (a call finished)
- CLOSED: append 0/1 to the window and keep only the last `window` results. If there are at least `min_samples`
  results AND failures/results >= `failure_ratio`: become OPEN (`opened_at=now`, window cleared).
- HALF_OPEN: success -> a fresh closed state (window cleared); failure -> OPEN again, timer restarted at `now`.
- OPEN: ignore (a late result from before it opened); return the state unchanged.

### `allow(st, now) -> (allowed, new state)`  (may we call it now?)
- CLOSED: yes.
- OPEN: no, until `open_s` seconds have passed since `opened_at`; then switch to HALF_OPEN
  (`half_open_at=now`, `probes=0`) and continue below.
- HALF_OPEN: let through at most `half_open_probes` probes (count them in `probes`), then say no.
  Safety net: if all probes were handed out but never reported back and `open_s` seconds passed since
  `half_open_at`, reset `probes` to 0 and `half_open_at` to `now` so the breaker cannot get stuck forever.

### `cooldown_left(st, now) -> float`
Seconds until an OPEN breaker lets probes through, rounded to 1 decimal, never negative; 0.0 if not OPEN.

Why: ratio over a count window (not "N failures in a row") copes with flaky providers; half-open probing avoids
slamming a recovering provider with full traffic.
