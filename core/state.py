"""Shared state in Redis, with an in-memory fallback.

Breaker state, 429 cooldowns and the chaos switch live here, so every gateway
instance sees the same values.

FallbackStore rules:
  - Normal: every get/set goes to Redis with a short deadline (default 0.25 s).
  - Redis fails or is too slow: log a loud WARNING once, switch to local memory,
    count it in redis_fallback_total, and start a background task that pings
    Redis every `retry_s` seconds.
  - While degraded we do NOT try Redis on each call (that would add the timeout
    to every request); every call served from memory bumps redis_fallback_total.
  - When the ping succeeds: log "REDIS BACK" and switch back. Redis is the shared
    truth, so whatever was written to memory meanwhile is simply left behind.
Values are stored as JSON strings.
"""
import asyncio
import json
import logging
import uuid

from redis.exceptions import RedisError

from core.atomic import GIVE_BACK_LUA, SLIDING_WINDOW_LUA, TAKE_LUA
from core.health import MemoryStore

log = logging.getLogger("gateway.state")

# Errors that mean "Redis is unavailable", as opposed to a bug in our code.
REDIS_DOWN = (RedisError, OSError, TimeoutError)


def make_redis_client(url: str, timeout_s: float):
    """Async Redis client with short timeouts and no hidden client-side retries."""
    from redis.asyncio import Redis
    from redis.asyncio.retry import Retry
    from redis.backoff import NoBackoff

    return Redis.from_url(url, socket_timeout=timeout_s, socket_connect_timeout=timeout_s,
                          retry=Retry(NoBackoff(), 0), decode_responses=True)


class FallbackStore:
    def __init__(self, redis_client, metrics, timeout_s: float = 0.25, retry_s: float = 2.0):
        self.redis = redis_client
        self.memory = MemoryStore()
        self.metrics = metrics
        self.timeout_s = timeout_s
        self.retry_s = retry_s
        self.using_redis = True
        self._reconnect_task: asyncio.Task | None = None
        metrics.redis_up.set(1)

    @property
    def backend(self) -> str:
        return "redis" if self.using_redis else "memory"

    # ---- public store API (same as MemoryStore) ----

    async def get_json(self, key: str):
        if self.using_redis:
            try:
                raw = await asyncio.wait_for(self.redis.get(key), self.timeout_s)
                return json.loads(raw) if raw is not None else None
            except REDIS_DOWN as e:
                self._fall_back(e)
        self.metrics.redis_fallback.inc()
        return await self.memory.get_json(key)

    async def set_json(self, key: str, value, ttl_s: float | None = None):
        if self.using_redis:
            try:
                px = int(ttl_s * 1000) if ttl_s else None
                await asyncio.wait_for(self.redis.set(key, json.dumps(value), px=px),
                                       self.timeout_s)
                return
            except REDIS_DOWN as e:
                self._fall_back(e)
        self.metrics.redis_fallback.inc()
        await self.memory.set_json(key, value, ttl_s)

    async def incr(self, key: str, ttl_s: float) -> int:
        """Counter for rate limits. INCR, then set the expiry only if none is set yet."""
        if self.using_redis:
            try:
                async def _incr():
                    n = await self.redis.incr(key)
                    await self.redis.expire(key, int(ttl_s), nx=True)
                    return n
                return int(await asyncio.wait_for(_incr(), self.timeout_s))
            except REDIS_DOWN as e:
                self._fall_back(e)
        self.metrics.redis_fallback.inc()
        return await self.memory.incr(key, ttl_s)

    # ---- atomic primitives (Lua in Redis; same meaning in memory, see core/atomic.py) ----

    async def _op(self, redis_call, memory_call):
        """Run on Redis with a deadline; on failure fall back to this process's memory."""
        if self.using_redis:
            try:
                return await asyncio.wait_for(redis_call(), self.timeout_s)
            except REDIS_DOWN as e:
                self._fall_back(e)
        self.metrics.redis_fallback.inc()
        return await memory_call()

    async def sliding_window(self, key: str, limit: int, window_s: float,
                             now: float) -> tuple[bool, float]:
        async def _redis():
            member = f"{now}:{uuid.uuid4().hex[:8]}"
            ok, retry = await self.redis.eval(SLIDING_WINDOW_LUA, 1, key, now, window_s, limit, member)
            return bool(ok), float(retry)
        return await self._op(_redis, lambda: self.memory.sliding_window(key, limit, window_s, now))

    async def window_count(self, key: str, window_s: float, now: float) -> int:
        async def _redis():
            return int(await self.redis.zcount(key, now - window_s, "+inf"))
        return await self._op(_redis, lambda: self.memory.window_count(key, window_s, now))

    async def take(self, key: str, amount: int, limit: int, ttl_s: float) -> tuple[bool, int]:
        async def _redis():
            ok, used = await self.redis.eval(TAKE_LUA, 1, key, amount, limit, int(ttl_s))
            return bool(ok), int(used)
        return await self._op(_redis, lambda: self.memory.take(key, amount, limit, ttl_s))

    async def give_back(self, key: str, amount: int) -> int:
        async def _redis():
            return int(await self.redis.eval(GIVE_BACK_LUA, 1, key, amount))
        return await self._op(_redis, lambda: self.memory.give_back(key, amount))

    async def set_nx(self, key: str, value, ttl_s: float) -> bool:
        async def _redis():
            return bool(await self.redis.set(key, json.dumps(value), px=int(ttl_s * 1000), nx=True))
        return await self._op(_redis, lambda: self.memory.set_nx(key, value, ttl_s))

    async def delete(self, key: str):
        async def _redis():
            await self.redis.delete(key)
        return await self._op(_redis, lambda: self.memory.delete(key))

    # ---- switching ----

    def _fall_back(self, err: Exception):
        if self.using_redis:
            log.warning("REDIS UNREACHABLE (%s: %s) - using in-memory state; instances no "
                        "longer share breaker/chaos state until Redis is back",
                        type(err).__name__, err)
        self.using_redis = False
        self.metrics.redis_up.set(0)
        if self._reconnect_task is None or self._reconnect_task.done():
            self._reconnect_task = asyncio.get_running_loop().create_task(self._reconnect_loop())

    async def try_reconnect(self) -> bool:
        """Ping Redis once; switch back to it if it answers."""
        try:
            await asyncio.wait_for(self.redis.ping(), self.timeout_s)
        except REDIS_DOWN:
            return False
        self.using_redis = True
        self.metrics.redis_up.set(1)
        log.warning("REDIS BACK - shared state restored")
        task = self._reconnect_task
        if task and task is not asyncio.current_task() and not task.done():
            task.cancel()  # a manual reconnect beat the background loop
        return True

    async def _reconnect_loop(self):
        while not self.using_redis:
            await asyncio.sleep(self.retry_s)
            await self.try_reconnect()

    async def close(self):
        if self._reconnect_task:
            self._reconnect_task.cancel()
        close = getattr(self.redis, "aclose", None)
        if close:
            try:
                await close()
            except REDIS_DOWN:
                pass
