"""Slice 6: Redis shared state with in-memory fallback.

Unit tests use fake Redis clients (no server needed).
Integration tests start a real redis-server on a free port and are skipped if
redis-server isn't installed.
"""
import asyncio
import logging
import shutil
import socket
import subprocess
import time

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

from core.metrics import Metrics
from core.state import FallbackStore
from main import create_app
from providers.mock import MockProvider
from tests.conftest import BODY, HEADERS


class DictRedis:
    """Healthy fake: just a dict."""

    def __init__(self):
        self.data, self.calls, self.down = {}, 0, False

    def _check(self):
        self.calls += 1
        if self.down:
            raise RedisConnectionError("connection refused")

    async def get(self, k):
        self._check()
        return self.data.get(k)

    async def set(self, k, v, px=None):
        self._check()
        self.data[k] = v

    async def ping(self):
        self._check()
        return True


def make_store(redis_client, retry_s=60.0):
    m = Metrics()
    return FallbackStore(redis_client, metrics=m, timeout_s=0.25, retry_s=retry_s), m


def fallback_count(m: Metrics) -> float:
    return m.registry.get_sample_value("redis_fallback_total") or 0.0


# ---------------- unit ----------------

async def test_healthy_redis_is_used_and_counter_stays_zero():
    r = DictRedis()
    store, m = make_store(r)
    await store.set_json("k", {"a": 1})
    assert await store.get_json("k") == {"a": 1}
    assert "k" in r.data and store.backend == "redis"
    assert fallback_count(m) == 0


async def test_redis_down_falls_back_logs_loudly_and_counts(caplog):
    r = DictRedis()
    r.down = True
    store, m = make_store(r)
    with caplog.at_level(logging.WARNING, logger="gateway.state"):
        await store.set_json("k", 1)
        assert await store.get_json("k") == 1          # served from memory
    assert store.backend == "memory"
    assert fallback_count(m) == 2                     # every op served from memory counts
    assert any("REDIS UNREACHABLE" in rec.getMessage() for rec in caplog.records)
    assert m.registry.get_sample_value("redis_up") == 0


async def test_while_degraded_redis_is_not_hit_on_every_call():
    r = DictRedis()
    r.down = True
    store, _ = make_store(r)
    for _ in range(10):
        await store.get_json("k")
    assert r.calls == 1  # only the first call tried Redis; the rest go straight to memory


async def test_switches_back_when_redis_answers_again(caplog):
    r = DictRedis()
    r.down = True
    store, m = make_store(r)
    await store.set_json("k", "mem")
    r.down = False
    with caplog.at_level(logging.WARNING, logger="gateway.state"):
        assert await store.try_reconnect() is True
    assert store.backend == "redis"
    assert m.registry.get_sample_value("redis_up") == 1
    assert any("REDIS BACK" in rec.getMessage() for rec in caplog.records)
    await store.set_json("k", "redis")
    assert r.data["k"] == '"redis"'


async def test_background_reconnect_loop_switches_back_by_itself():
    r = DictRedis()
    r.down = True
    store, _ = make_store(r, retry_s=0.01)
    await store.get_json("k")
    r.down = False
    for _ in range(100):
        if store.backend == "redis":
            break
        await asyncio.sleep(0.01)
    assert store.backend == "redis"
    await store.close()


async def test_hung_redis_hits_short_timeout():
    class HungRedis(DictRedis):
        async def get(self, k):
            await asyncio.sleep(5)

    store, m = make_store(HungRedis())
    t = time.perf_counter()
    assert await store.get_json("k") is None
    assert time.perf_counter() - t < 1.0
    assert store.backend == "memory"


def test_app_keeps_answering_when_redis_unreachable(settings):
    settings.redis_url = "redis://127.0.0.1:1"  # nothing listens on port 1
    app = create_app(settings, providers=[MockProvider("mock-a", latency_s=0)])
    with TestClient(app) as c:
        r = c.post("/v1/chat/completions", json=BODY, headers=HEADERS)
        assert r.status_code == 200 and r.headers["x-served-by"] == "mock-a"
        assert c.get("/status").json()["state_backend"] == "memory"
        metrics = c.get("/metrics").text
    line = next(ln for ln in metrics.splitlines() if ln.startswith("redis_fallback_total"))
    assert float(line.split()[-1]) > 0


def test_no_redis_url_means_memory_only_without_warnings(settings, caplog):
    with caplog.at_level(logging.WARNING, logger="gateway.state"):
        with TestClient(create_app(settings, providers=[MockProvider("mock-a")])) as c:
            assert c.get("/status").json()["state_backend"] == "memory"
    assert not caplog.records


# ---------------- integration: real redis-server ----------------

def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class RedisServer:
    def __init__(self):
        self.port = _free_port()
        self.proc = None

    def start(self):
        self.proc = subprocess.Popen(
            ["redis-server", "--port", str(self.port), "--save", "", "--appendonly", "no"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.1).close()
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("redis-server did not start")

    def stop(self):
        self.proc.terminate()
        self.proc.wait(5)

    @property
    def url(self):
        return f"redis://127.0.0.1:{self.port}"


@pytest.fixture
def redis_server():
    if not shutil.which("redis-server"):
        pytest.skip("redis-server not installed")
    srv = RedisServer()
    srv.start()
    yield srv
    if srv.proc.poll() is None:
        srv.stop()


def _two_mocks():
    return [MockProvider("mock-a", latency_s=0), MockProvider("mock-b", latency_s=0)]


def _post(c, rid="r"):
    return c.post("/v1/chat/completions", json=BODY, headers={**HEADERS, "x-request-id": rid})


@pytest.mark.redis
def test_two_instances_share_chaos_and_breaker_through_redis(settings, redis_server):
    settings.redis_url = redis_server.url
    with TestClient(create_app(settings, providers=_two_mocks())) as a, \
         TestClient(create_app(settings, providers=_two_mocks())) as b:
        assert a.get("/status").json()["state_backend"] == "redis"
        a.post("/chaos/mock-a?mode=fail")                  # set on instance A
        for i in range(3):
            assert _post(b, f"b{i}").headers["x-served-by"] == "mock-b"  # B obeys it
        # B's failures opened the breaker; A sees it too and skips mock-a
        a_status = {p["name"]: p for p in a.get("/status").json()["providers"]}
        assert a_status["mock-a"]["breaker"] == "open"
        r = _post(a, "a1")
        assert r.headers["x-served-by"] == "mock-b"


@pytest.mark.redis
def test_kill_redis_keeps_serving_then_switches_back(settings, redis_server):
    settings.redis_url = redis_server.url
    settings.redis_retry_s = 0.1
    app = create_app(settings, providers=_two_mocks())
    with TestClient(app) as c:
        assert _post(c).status_code == 200
        assert c.get("/status").json()["state_backend"] == "redis"

        redis_server.stop()                                  # kill Redis
        for i in range(3):
            assert _post(c, f"down{i}").status_code == 200   # still answering
        assert c.get("/status").json()["state_backend"] == "memory"
        assert app.state.metrics.registry.get_sample_value("redis_fallback_total") > 0

        redis_server.start()                                 # bring it back, same port
        for _ in range(50):
            if c.get("/status").json()["state_backend"] == "redis":
                break
            time.sleep(0.1)
        assert c.get("/status").json()["state_backend"] == "redis"
        assert _post(c, "back").status_code == 200
