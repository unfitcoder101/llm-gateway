# ADR 0002: Shared state in Redis, with in-memory fallback

Status: accepted (`core/state.py`, `core/health.py`)

## Context
Breaker state, 429 cooldowns and chaos mode must be shared by every gateway replica, otherwise
each replica learns about an outage separately. But the gateway must not become unavailable just
because Redis is.

## Options
1. **Memory only.** No dependency, but replicas disagree.
2. **Redis only, fail closed.** Consistent, but a Redis outage is a gateway outage.
3. **Redis with fallback to local memory (chosen).** Availability over consistency.
4. **Redis plus local cache of reads.** Faster, but stale breaker state hides outages.

## Decision
Every store call has a 0.25 s deadline. On failure we log loudly, switch to memory, count
`redis_fallback_total`, and ping Redis in the background to switch back.

## Tradeoffs (what is lost during fallback)
- Replicas no longer share breaker, cooldown, chaos, rate-limit or budget counters. Each replica
  enforces limits alone, so the effective global limit becomes `limit x replicas`.
- State written to memory is abandoned when Redis returns.
- Idempotency keys and cached responses are per-replica until Redis is back.
See `docs/RELIABILITY-GUARANTEES.md` for the full list per feature.
