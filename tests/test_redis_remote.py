"""Remote (Upstash-style) Redis: TLS URL, separate connect/command timeouts, rejected commands,
and loud degradation. All with fakes: no network, no Redis server.

Docs used for the command audit are cited in docs/DEPLOY.md (section "Upstash audit").
"""
import asyncio
import logging

from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError

from config import Settings
from core.atomic import GIVE_BACK_LUA, SLIDING_WINDOW_LUA, TAKE_LUA
from core.metrics import Metrics
from core.state import FallbackStore, make_redis_client


def sample(m: Metrics, name: str, **labels) -> float:
    return m.registry.get_sample_value(name, labels) or 0.0


class FakeRedis:
    """Dict-backed fake with the commands FallbackStore uses; every call is recorded."""

    def __init__(self):
        self.data: dict = {}
        self.expiries: dict = {}
        self.zsets: dict = {}
        self.calls: list[str] = []
        self.down = False
        self.delay = 0.0              # seconds each call takes
        self.first_call_delay = 0.0   # extra delay on the very first call (slow TLS handshake)
        self.reject: dict[str, str] = {}   # command name -> ResponseError message
        self._first = True

    async def _enter(self, cmd: str):
        self.calls.append(cmd)
        if self.down:
            raise RedisConnectionError("connection refused")
        d = self.delay + (self.first_call_delay if self._first else 0.0)
        self._first = False
        if d:
            await asyncio.sleep(d)
        if cmd in self.reject:
            raise ResponseError(self.reject[cmd])

    async def get(self, k):
        await self._enter("GET")
        return self.data.get(k)

    async def mget(self, keys):
        await self._enter("MGET")
        return [self.data.get(k) for k in keys]

    async def set(self, k, v, px=None, nx=False, keepttl=False):
        await self._enter("SET")
        if nx and k in self.data:
            return None
        self.data[k] = v
        return True

    async def incr(self, k):
        await self._enter("INCR")
        self.data[k] = int(self.data.get(k, 0)) + 1
        return self.data[k]

    async def incrby(self, k, n):
        await self._enter("INCRBY")
        self.data[k] = int(self.data.get(k, 0)) + int(n)
        return self.data[k]

    async def expire(self, k, s, nx=False):
        await self._enter("EXPIRE NX" if nx else "EXPIRE")
        if nx and k in self.expiries:
            return 0
        self.expiries[k] = s
        return 1

    async def ttl(self, k):
        await self._enter("TTL")
        if k not in self.data:
            return -2
        return self.expiries.get(k, -1)

    async def exists(self, k):
        await self._enter("EXISTS")
        return int(k in self.data)

    async def zremrangebyscore(self, k, lo, hi):
        await self._enter("ZREMRANGEBYSCORE")
        z = self.zsets.setdefault(k, {})
        for m in [m for m, sc in z.items() if sc <= float(hi)]:
            del z[m]

    async def zcard(self, k):
        await self._enter("ZCARD")
        return len(self.zsets.get(k, {}))

    async def zadd(self, k, mapping):
        await self._enter("ZADD")
        self.zsets.setdefault(k, {}).update(mapping)

    async def zrange(self, k, a, b, withscores=False):
        await self._enter("ZRANGE")
        return sorted(self.zsets.get(k, {}).items(), key=lambda t: t[1])[:1]

    async def pexpire(self, k, ms):
        await self._enter("PEXPIRE")
        return 1

    async def delete(self, k):
        await self._enter("DEL")
        self.data.pop(k, None)

    async def ping(self):
        await self._enter("PING")
        return True

    async def zcount(self, k, lo, hi):
        await self._enter("ZCOUNT")
        return 0

    async def eval(self, script, numkeys, *args):
        await self._enter("EVAL")
        if script == SLIDING_WINDOW_LUA:
            return [1, "0"]
        if script == TAKE_LUA:
            return [1, int(args[1])]
        if script == GIVE_BACK_LUA:
            return 0
        raise AssertionError("unknown script")


def make(fake, **kw):
    m = Metrics()
    kw.setdefault("timeout_s", 0.1)
    kw.setdefault("retry_s", 60.0)
    return FallbackStore(fake, m, **kw), m


# ---------------- TLS and the two timeouts ----------------

def test_rediss_url_uses_tls_and_both_timeouts_are_applied():
    c = make_redis_client("rediss://default:pw@example-1234.upstash.io:6379", 1.0, 5.0)
    pool = c.connection_pool
    assert "SSL" in pool.connection_class.__name__
    kw = pool.connection_kwargs
    assert kw["socket_timeout"] == 1.0            # per command
    assert kw["socket_connect_timeout"] == 5.0    # connection establishment (TCP + TLS handshake)
    assert kw["host"] == "example-1234.upstash.io" and kw["port"] == 6379


def test_plain_redis_url_is_not_tls_and_connect_timeout_defaults_to_command_timeout():
    c = make_redis_client("redis://localhost:6379", 0.25)
    assert "SSL" not in c.connection_pool.connection_class.__name__
    assert c.connection_pool.connection_kwargs["socket_connect_timeout"] == 0.25


def test_settings_read_both_timeouts_from_env(monkeypatch):
    monkeypatch.setenv("REDIS_TIMEOUT_S", "1.5")
    monkeypatch.setenv("REDIS_CONNECT_TIMEOUT_S", "7")
    s = Settings.from_env()
    assert (s.redis_timeout_s, s.redis_connect_timeout_s) == (1.5, 7.0)


def test_documented_defaults_suit_a_remote_tls_redis(monkeypatch):
    monkeypatch.delenv("REDIS_TIMEOUT_S", raising=False)
    monkeypatch.delenv("REDIS_CONNECT_TIMEOUT_S", raising=False)
    s = Settings.from_env()
    assert s.redis_timeout_s >= 1.0 and s.redis_connect_timeout_s >= 5.0


async def test_slow_first_connection_does_not_push_us_into_memory():
    fake = FakeRedis()
    fake.first_call_delay = 0.3          # a slow first TLS handshake, longer than the command deadline
    store, m = make(fake, timeout_s=0.1, connect_timeout_s=1.0)
    await store.set_json("k", 1)
    assert store.backend == "redis" and sample(m, "redis_fallback_total") == 0
    assert fake.data["k"] == "1"


async def test_after_the_first_success_the_short_command_deadline_applies_again():
    fake = FakeRedis()
    store, m = make(fake, timeout_s=0.1, connect_timeout_s=1.0)
    await store.set_json("k", 1)         # warms the connection
    fake.delay = 0.3                     # now a command is slow: that is a real problem
    await store.set_json("k", 2)
    assert store.backend == "memory"


async def test_without_a_connect_timeout_the_old_behaviour_is_kept():
    fake = FakeRedis()
    fake.first_call_delay = 0.3
    store, _ = make(fake, timeout_s=0.1)   # connect_timeout_s defaults to timeout_s
    await store.set_json("k", 1)
    assert store.backend == "memory"


async def test_recovery_ping_gets_the_connect_allowance_and_switches_back():
    fake = FakeRedis()
    store, m = make(fake, timeout_s=0.1, connect_timeout_s=1.0)
    await store.set_json("k", 1)
    fake.down = True
    await store.get_json("k")
    assert store.backend == "memory" and sample(m, "redis_up") == 0
    fake.down = False
    fake.first_call_delay = 0.3
    fake._first = True                   # the reconnect has to handshake again
    assert await store.try_reconnect()
    assert store.backend == "redis" and sample(m, "redis_up") == 1


async def test_warm_up_connects_before_traffic_and_never_raises():
    fake = FakeRedis()
    store, _ = make(fake, timeout_s=0.1, connect_timeout_s=1.0)
    fake.first_call_delay = 0.3
    await store.warm_up()
    assert fake.calls == ["PING"] and store.backend == "redis"
    fake.down = True
    store2, _ = make(fake, timeout_s=0.1, connect_timeout_s=0.2)
    await store2.warm_up()               # unreachable: logs and falls back, does not raise
    assert store2.backend == "memory"


# ---------------- a rejected command is NOT "Redis is down" ----------------

async def test_expire_nx_rejected_uses_the_plain_alternative_loudly(caplog):
    fake = FakeRedis()
    fake.reject["EXPIRE NX"] = "ERR syntax error"
    store, m = make(fake)
    with caplog.at_level(logging.WARNING, logger="gateway.state"):
        assert await store.incr("cap:1", 60) == 1
        assert await store.incr("cap:1", 60) == 2
    assert store.backend == "redis"                      # Redis itself is fine
    assert fake.expiries["cap:1"] == 60                       # expiry still set (first INCR only)
    assert sample(m, "redis_unsupported_total", feature="expire_nx") == 1   # latched once
    assert sample(m, "redis_compat_ops_total", op="incr") == 2
    assert sum("EXPIRE NX" in r.message and "UNSUPPORTED" in r.message for r in caplog.records) == 1


async def test_lua_rejected_uses_plain_commands_loudly(caplog):
    fake = FakeRedis()
    fake.reject["EVAL"] = "ERR unknown command 'eval'"
    store, m = make(fake)
    with caplog.at_level(logging.WARNING, logger="gateway.state"):
        ok, _ = await store.sliding_window("rl:x", 5, 60.0, 100.0)
    assert store.backend == "redis"
    assert sample(m, "redis_unsupported_total", feature="lua") == 1
    assert sample(m, "redis_compat_ops_total", op="sliding_window") >= 1
    assert any("UNSUPPORTED" in r.message and "NOT atomic" in r.message for r in caplog.records)


async def test_other_command_errors_are_counted_logged_and_served_from_memory(caplog):
    fake = FakeRedis()
    fake.reject["GET"] = "ERR max daily request limit exceeded"
    store, m = make(fake)
    with caplog.at_level(logging.WARNING, logger="gateway.state"):
        assert await store.get_json("k") is None
        assert await store.get_json("k") is None
    assert store.backend == "redis"                      # not a connection failure: no flapping
    assert sample(m, "redis_command_errors_total", op="get_json") == 2
    assert sample(m, "redis_fallback_total") == 2
    # the message is logged loudly, but only once per op per minute (no log flood)
    assert sum("REDIS COMMAND REJECTED" in r.message for r in caplog.records) == 1


# ---------------- many keys in one command ----------------

async def test_get_many_json_is_one_command_and_falls_back_like_the_rest():
    fake = FakeRedis()
    store, m = make(fake)
    await store.set_json("a", {"x": 1})
    fake.calls.clear()
    assert await store.get_many_json(["a", "b"]) == [{"x": 1}, None]
    assert fake.calls == ["MGET"]
    fake.down = True
    assert await store.get_many_json(["a", "b"]) == [None, None]
    assert store.backend == "memory"
