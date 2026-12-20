# ADR 0006: Atomic sliding-window limiter in Redis (Lua)

Status: accepted (Phase 2, `core/limiter.py`)

## Context
Fixed windows allow a 2x burst at a window boundary (ADR 0003).

## Options
1. Keep fixed window.
2. **Sliding-window log in a sorted set, evaluated by a Lua script (chosen).** Atomic, exact.
3. Token bucket in Lua. Good for bursts; harder to explain a hard "N per minute" promise.

## Decision
One Lua script removes old entries, counts, and adds the new one atomically. In-memory fallback
uses the same algorithm with a deque. Tests cover the 00:59/01:00 boundary and concurrent callers.

## Tradeoffs
Memory is O(limit) per key. During Redis outage each replica limits alone.
