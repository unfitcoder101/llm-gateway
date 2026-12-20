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
import time
import uuid

from redis.exceptions import RedisError, ResponseError

from core import compat
from core.atomic import GIVE_BACK_LUA, SLIDING_WINDOW_LUA, TAKE_LUA
from core.health import MemoryStore

log = logging.getLogger("gateway.state")

# Errors that mean "Redis is unavailable", as opposed to a bug in our code.
REDIS_DOWN = (RedisError, OSError, TimeoutError)


def make_redis_client(url: str, timeout_s: float, connect_timeout_s: float | None = None):
    """Async Redis client; no hidden client-side retries.

    timeout_s         = per command (socket read/write).
    connect_timeout_s = opening a connection (TCP + TLS handshake); defaults to timeout_s.
    A `rediss://` URL turns on TLS (redis-py picks its SSL connection class from the scheme).
    """
    from redis.asyncio import Redis
    from redis.asyncio.retry import Retry
    from redis.backoff import NoBackoff

    ct = timeout_s if connect_timeout_s is None else connect_timeout_s
    return Redis.from_url(url, socket_timeout=timeout_s, socket_connect_timeout=ct,
                          retry=Retry(NoBackoff(), 0), decode_responses=True)


# Words in a server error that mean "this server does not support that command or option".
_UNSUPPORTED = ("unknown command", "unknown subcommand", "not supported", "unsupported",
                "syntax error", "not allowed", "disabled")


def _is_unsupported(err: Exception) -> bool:
    return any(w in str(err).lower() for w in _UNSUPPORTED)


class FallbackStore:
    def __init__(self, redis_client, metrics, timeout_s: float = 0.25, retry_s: float = 2.0,
                 connect_timeout_s: float | None = None):
        self.redis = redis_client
        self.memory = MemoryStore()
        self.metrics = metrics
        self.timeout_s = timeout_s
        self.retry_s = retry_s
        # Extra time granted while no connection has worked yet (first call, or after an outage):
        # opening a TLS connection to a remote Redis takes longer than one command on it.
        self._connect_extra = connect_timeout_s or 0.0
        self._warm = False
        self.using_redis = True
        self._lua_ok = True          # false once the server rejected EVAL (then core/compat.py is used)
        self._expire_nx_ok = True    # false once the server rejected EXPIRE ... NX
        self._last_reject_log: dict[str, float] = {}
        self._reconnect_task: asyncio.Task | None = None
        metrics.redis_up.set(1)

    @property
    def backend(self) -> str:
        return "redis" if self.using_redis else "memory"

    def _deadline(self) -> float:
        return self.timeout_s if self._warm else self.timeout_s + self._connect_extra

    # ---- one place that runs an operation on Redis, or on memory when Redis cannot ----

    async def _run(self, op: str, redis_call, memory_call):
        if self.using_redis:
            try:
                result = await asyncio.wait_for(redis_call(), self._deadline())
                self._warm = True
                return result
            except ResponseError as e:      # Redis answered "no": it is up, so do not switch backend
                self._command_rejected(op, e)
            except REDIS_DOWN as e:
                self._fall_back(e)
        self.metrics.redis_fallback.inc()
        return await memory_call()

    def _command_rejected(self, op: str, err: Exception):
        self.metrics.redis_command_errors.labels(op=op).inc()
        now = time.monotonic()
        if now - self._last_reject_log.get(op, -1e9) >= 60:   # loud, but not one line per request
            self._last_reject_log[op] = now
            log.warning("REDIS COMMAND REJECTED (op=%s): %s - this call is served from memory "
                        "(not shared between instances); see redis_command_errors_total", op, err)

    def _latch_unsupported(self, feature: str, err: Exception, consequence: str):
        self.metrics.redis_unsupported.labels(feature=feature).inc()
        log.warning("REDIS FEATURE UNSUPPORTED (%s): %s - %s", feature, err, consequence)

    # ---- public store API (same as MemoryStore) ----

    async def get_json(self, key: str):
        async def _redis():
            raw = await self.redis.get(key)
            return json.loads(raw) if raw is not None else None
        return await self._run("get_json", _redis, lambda: self.memory.get_json(key))

    async def get_many_json(self, keys: list[str]) -> list:
        """Several keys in ONE command (MGET). Used by /status to keep Redis traffic small."""
        if not keys:
            return []

        async def _redis():
            return [json.loads(r) if r is not None else None for r in await self.redis.mget(keys)]
        return await self._run("get_many_json", _redis, lambda: self.memory.get_many_json(keys))

    async def set_json(self, key: str, value, ttl_s: float | None = None):
        async def _redis():
            px = int(ttl_s * 1000) if ttl_s else None
            await self.redis.set(key, json.dumps(value), px=px)
        return await self._run("set_json", _redis, lambda: self.memory.set_json(key, value, ttl_s))

    async def incr(self, key: str, ttl_s: float) -> int:
        """Counter for rate limits. INCR, then set the expiry only if none is set yet."""
        async def _redis():
            if not self._expire_nx_ok:
                self.metrics.redis_compat_ops.labels(op="incr").inc()
                return await compat.incr_with_expiry(self.redis, key, ttl_s)
            n = int(await self.redis.incr(key))
            try:
                await self.redis.expire(key, int(ttl_s), nx=True)
            except ResponseError as e:
                if not _is_unsupported(e):
                    raise
                self._expire_nx_ok = False
                self._latch_unsupported("expire_nx", e, "EXPIRE NX was rejected; using INCR + TTL check + EXPIRE instead "
                                        "(same result, one extra command)")
                self.metrics.redis_compat_ops.labels(op="incr").inc()
                if await self.redis.ttl(key) < 0:
                    await self.redis.expire(key, int(ttl_s))
            return n
        return await self._run("incr", _redis, lambda: self.memory.incr(key, ttl_s))

    # ---- atomic primitives (Lua in Redis; same meaning in memory, see core/atomic.py) ----

    async def _lua(self, op: str, script: str, numkeys: int, args: tuple, plain):
        """EVAL the script; if the server rejects EVAL, run the NON-atomic plain version, loudly."""
        if self._lua_ok:
            try:
                return await self.redis.eval(script, numkeys, *args)
            except ResponseError as e:
                if not _is_unsupported(e):
                    raise
                self._lua_ok = False
                self._latch_unsupported(
                    "lua", e, "using plain commands that are NOT atomic: limits and budgets can be "
                              "exceeded slightly when several instances run at once")
        self.metrics.redis_compat_ops.labels(op=op).inc()
        return await plain()

    async def sliding_window(self, key: str, limit: int, window_s: float,
                             now: float) -> tuple[bool, float]:
        async def _redis():
            member = f"{now}:{uuid.uuid4().hex[:8]}"
            res = await self._lua("sliding_window", SLIDING_WINDOW_LUA, 1,
                                  (key, now, window_s, limit, member),
                                  lambda: compat.sliding_window(self.redis, key, limit, window_s, now, member))
            if isinstance(res, tuple):
                return res
            ok, retry = res
            return bool(ok), float(retry)
        return await self._run("sliding_window", _redis,
                               lambda: self.memory.sliding_window(key, limit, window_s, now))

    async def window_count(self, key: str, window_s: float, now: float) -> int:
        async def _redis():
            return int(await self.redis.zcount(key, now - window_s, "+inf"))
        return await self._run("window_count", _redis,
                               lambda: self.memory.window_count(key, window_s, now))

    async def take(self, key: str, amount: int, limit: int, ttl_s: float) -> tuple[bool, int]:
        async def _redis():
            res = await self._lua("take", TAKE_LUA, 1, (key, amount, limit, int(ttl_s)),
                                  lambda: compat.take(self.redis, key, amount, limit, ttl_s))
            return bool(res[0]), int(res[1])
        return await self._run("take", _redis, lambda: self.memory.take(key, amount, limit, ttl_s))

    async def give_back(self, key: str, amount: int) -> int:
        async def _redis():
            return int(await self._lua("give_back", GIVE_BACK_LUA, 1, (key, amount),
                                       lambda: compat.give_back(self.redis, key, amount)))
        return await self._run("give_back", _redis, lambda: self.memory.give_back(key, amount))

    async def set_nx(self, key: str, value, ttl_s: float) -> bool:
        async def _redis():
            return bool(await self.redis.set(key, json.dumps(value), px=int(ttl_s * 1000), nx=True))
        return await self._run("set_nx", _redis, lambda: self.memory.set_nx(key, value, ttl_s))

    async def delete(self, key: str):
        async def _redis():
            await self.redis.delete(key)
        return await self._run("delete", _redis, lambda: self.memory.delete(key))

    async def warm_up(self):
        """Open the connection once at startup (TLS handshake included). Never raises."""
        try:
            await asyncio.wait_for(self.redis.ping(), self.timeout_s + self._connect_extra)
            self._warm = True
        except REDIS_DOWN as e:
            self._fall_back(e)

    # ---- switching ----

    def _fall_back(self, err: Exception):
        if self.using_redis:
            log.warning("REDIS UNREACHABLE (%s: %s) - using in-memory state; instances no "
                        "longer share breaker/chaos state until Redis is back",
                        type(err).__name__, err)
        self.using_redis = False
        self._warm = False   # the next connection has to be opened again
        self.metrics.redis_up.set(0)
        if self._reconnect_task is None or self._reconnect_task.done():
            self._reconnect_task = asyncio.get_running_loop().create_task(self._reconnect_loop())

    async def try_reconnect(self) -> bool:
        """Ping Redis once; switch back to it if it answers."""
        try:
            await asyncio.wait_for(self.redis.ping(), self.timeout_s + self._connect_extra)
        except REDIS_DOWN:
            return False
        self.using_redis = True
        self._warm = True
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
