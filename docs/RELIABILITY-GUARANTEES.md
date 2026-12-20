# Reliability guarantees: what holds, and what is lost when Redis dies

State lives in Redis when healthy (shared by all replicas) and in each process's memory otherwise
(`core/state.py`). "Lost" below means: the guarantee degrades to per-replica or disappears.

| Feature | Guarantee with Redis | While Redis is down (memory fallback) | After Redis returns |
|---|---|---|---|
| Per-IP rate limit (sliding window, Lua) | at most N hits in ANY 60 s across all replicas | each replica limits alone: global limit becomes N x replicas | window starts from Redis' view; memory hits are forgotten |
| Daily cap | one global counter | per-replica counters | memory counts forgotten |
| Tenant token/cost budget (atomic reserve) | tenant cannot overspend, even concurrently | each replica has its own copy of the budget: overspend up to budget x replicas | budget state in Redis resumes; refunds for in-flight memory reservations are lost (harmless: they were memory-only) |
| Idempotency keys | a key replays on any replica | key known only to the replica that saw it: a retry on another replica runs again (double charge possible) | keys written to memory are forgotten |
| Breaker / cooldown / chaos mode | shared: a breaker opened on replica A is respected by B | each replica learns outages on its own (takes up to min_samples failures each) | Redis state resumes |
| Concurrency limit, retry budget, hedge budget, coalescing | per process (never in Redis) | unchanged | unchanged |
| Traces (SQLite) | per process file | unchanged | unchanged |

## Other guarantees and their limits
- **Atomic budgets**: `reserve` is a single Lua call; `tests/test_atomic.py` and
  `tests/test_protect.py` run 40-50 concurrent reservations and check the limit is never exceeded.
- **Clock**: sliding-window and budget day boundaries use the caller's clock (passed into Lua, not
  `redis TIME`) so tests are deterministic. Replica clock skew of s seconds can shift a window by s.
- **Idempotency**: only successful (200) responses are stored; failures delete the key so a retry can
  run. The same key + different body = 422. Concurrent duplicates wait (up to 10 s), then get 409.
- **Coalescing** is per process, only for non-streaming requests at temperature <= 0.2, and never
  across tenants. If the last waiting client leaves, the shared upstream call is cancelled.
- **Load shedding** never queues: a full provider is skipped; if all are full the answer is 503 with `Retry-After: 1`.
- **Retry budget**: retries <= ~ratio x requests (+ a small starting allowance). During an outage the
  gateway stops multiplying load; the cost is that some transient errors are not retried.
- **Hedging**: the loser is cancelled, and its outcome is not fed to the breaker. Slowness that never
  errors is therefore invisible to the breaker while hedging hides it. Hedges are capped by a budget.
- **Streaming**: see `docs/STREAMING.md`; failover only before the first chunk.

## What is verified, and how
Real `redis-server` tests: `tests/test_atomic.py` (redis param), `tests/test_slice6_state.py`,
`tests/test_pipeline_http.py::test_redis_outage_in_memory_fallback_loses_shared_limits`.
Multi-process verification is in Phase 7 (`docs/MULTI-REPLICA.md`).
