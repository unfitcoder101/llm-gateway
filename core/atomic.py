"""Atomic primitives shared by the limiter, budgets and idempotency.

Each primitive exists twice with the SAME meaning:
  - a Lua script that Redis runs atomically (so two gateway replicas cannot race), and
  - a plain-Python version on MemoryStore (atomic because asyncio never switches tasks
    between two statements that contain no `await`).
FallbackStore (core/state.py) picks Redis, or memory when Redis is unreachable.
Time (`now`) is passed in by the caller, so tests control it and Lua stays deterministic.
Tradeoff: replicas' clocks must be roughly in sync (see docs/RELIABILITY-GUARANTEES.md).
"""

# Sliding-window log: one sorted-set entry per accepted request, scored by time.
# KEYS[1]=key  ARGV: now, window_s, limit, unique member
# returns {1, "0"} if allowed, else {0, "<seconds until the oldest entry expires>"}
SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
if redis.call('ZCARD', key) < limit then
  redis.call('ZADD', key, now, ARGV[4])
  redis.call('PEXPIRE', key, math.ceil(window * 1000) + 1000)
  return {1, '0'}
end
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
return {0, tostring(tonumber(oldest[2]) + window - now)}
"""
          
# Reserve `amount` from a counter only if it stays within `limit` (0 = unlimited).
# KEYS[1]=key  ARGV: amount, limit, ttl_s    returns {1|0, used_after_or_current}
TAKE_LUA = """
local cur = tonumber(redis.call('GET', KEYS[1]) or '0')
local amt = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
if limit > 0 and cur + amt > limit then return {0, cur} end
local n = redis.call('INCRBY', KEYS[1], amt)
if redis.call('TTL', KEYS[1]) < 0 then redis.call('EXPIRE', KEYS[1], tonumber(ARGV[3])) end
return {1, n}
"""

# Subtract (refund) from a counter, never below zero.   KEYS[1]=key  ARGV: amount
GIVE_BACK_LUA = """
local cur = tonumber(redis.call('GET', KEYS[1]) or '0')
local n = math.max(0, cur - tonumber(ARGV[1]))
if redis.call('EXISTS', KEYS[1]) == 1 then redis.call('SET', KEYS[1], n, 'KEEPTTL') end
return n
"""
