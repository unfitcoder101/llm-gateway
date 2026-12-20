# ADR 0003: Fixed-window per-IP limit first, sliding window later

Status: superseded by ADR 0006 for the per-IP limiter (done in Phase 2). The global daily cap still uses a fixed UTC-day counter on purpose (a calendar day is the policy).

## Context
Public demo needs an abuse brake that is trivial to reason about.

## Options
1. **Fixed window counter** (INCR + EXPIRE per minute bucket). One round trip, easy to test.
2. **Sliding window log / sorted set.** Exact, more memory and Redis work.
3. **Token bucket.** Allows bursts, smooth refill, needs atomic read-modify-write (Lua).

## Decision
Started with a fixed window. Known flaw: a caller can send `limit` requests at 00:59 and `limit`
more at 01:00, i.e. 2x the limit in about one second. Phase 2 adds an atomic Lua sliding-window
limiter and a test for exactly that boundary.

## Tradeoffs
Fixed window is cheap and was good enough for slices 1-11; it is documented as boundary-bursty.
