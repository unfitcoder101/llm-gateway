"""Plain-command versions of the three Lua scripts in core/atomic.py.

Used ONLY if the Redis server rejects EVAL (a host that does not support Lua).
They give the same answers but are NOT atomic: two gateway replicas can interleave between
the commands, so limits can be exceeded by a small amount under concurrency. FallbackStore
logs this loudly and counts every use (redis_compat_ops_total), so it never happens quietly.
"""


async def sliding_window(r, key: str, limit: int, window_s: float, now: float, member: str):
    await r.zremrangebyscore(key, "-inf", now - window_s)
    if await r.zcard(key) < limit:
        await r.zadd(key, {member: now})
        await r.pexpire(key, int(window_s * 1000) + 1000)
        return True, 0.0
    oldest = await r.zrange(key, 0, 0, withscores=True)
    return False, float(oldest[0][1]) + window_s - now


async def take(r, key: str, amount: int, limit: int, ttl_s: float):
    cur = int(await r.get(key) or 0)
    if limit > 0 and cur + amount > limit:
        return False, cur
    n = int(await r.incrby(key, amount))
    if await r.ttl(key) < 0:
        await r.expire(key, int(ttl_s))
    return True, n


async def give_back(r, key: str, amount: int) -> int:
    cur = int(await r.get(key) or 0)
    n = max(0, cur - amount)
    if await r.exists(key):
        await r.set(key, n, keepttl=True)
    return n


async def incr_with_expiry(r, key: str, ttl_s: float) -> int:
    """INCR, then set the expiry if the key has none (EXPIRE ... NX written with plain commands)."""
    n = int(await r.incr(key))
    if n == 1 or await r.ttl(key) < 0:
        await r.expire(key, int(ttl_s))
    return n
