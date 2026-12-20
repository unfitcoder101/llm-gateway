"""How many Redis commands does one request make? Counted by running the real app against a
recording fake (tests/test_redis_remote.py::FakeRedis), so the numbers in docs/DEPLOY.md come
from code, not from guessing. Upstash bills an EVAL as 1 command plus one per redis.call inside
the script (https://upstash.com/docs/redis/overall/billing); the inner counts below are read
from the Lua scripts in core/atomic.py.
"""
from collections import Counter

import pytest
from fastapi.testclient import TestClient

import main
from main import create_app
from providers.mock import MockProvider
from tests.conftest import BODY, HEADERS
from tests.test_redis_remote import FakeRedis

# redis.call() count inside each script on the common path (see core/atomic.py):
#   sliding window, request allowed: ZREMRANGEBYSCORE, ZCARD, ZADD, PEXPIRE = 4
LUA_INNER_SLIDING_ALLOWED = 4


@pytest.fixture
def app_and_fake(settings, monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(main, "make_redis_client", lambda *a, **k: fake)
    settings.redis_url = "redis://fake"
    settings.trust_proxy_headers = False
    app = create_app(settings, providers=[MockProvider("mock-a", latency_s=0),
                                          MockProvider("mock-b", latency_s=0)])
    return app, fake


def test_status_makes_four_commands_whatever_the_provider_count(app_and_fake):
    app, fake = app_and_fake
    with TestClient(app) as c:
        fake.calls.clear()                      # ignore the startup PING
        assert c.get("/status").json()["state_backend"] == "redis"
        counts = Counter(fake.calls)
    # breaker+cooldown keys, chaos keys: 1 MGET each; usage: 1 ZCOUNT + 1 GET
    assert counts == Counter({"MGET": 2, "ZCOUNT": 1, "GET": 1})


def test_status_commands_do_not_grow_with_providers(settings, monkeypatch):
    totals = []
    for n in (2, 4):
        fake = FakeRedis()
        monkeypatch.setattr(main, "make_redis_client", lambda *a, _f=fake, **k: _f)
        settings.redis_url = "redis://fake"
        app = create_app(settings, providers=[MockProvider(f"mock-{i}", latency_s=0) for i in range(n)])
        with TestClient(app) as c:
            fake.calls.clear()
            c.get("/status")
            totals.append(len(fake.calls))
    assert totals[0] == totals[1] == 4


def test_one_chat_request_command_count_is_recorded(app_and_fake):
    """Exact count for a plain request served by the first mock on the first try."""
    app, fake = app_and_fake
    with TestClient(app) as c:
        fake.calls.clear()
        r = c.post("/v1/chat/completions", json=BODY, headers=HEADERS)
        assert r.status_code == 200 and r.headers["x-served-by"] == "mock-a"
        counts = Counter(fake.calls)
    client_commands = sum(counts.values())
    billed = client_commands + counts["EVAL"] * LUA_INNER_SLIDING_ALLOWED
    print("CHAT client commands:", dict(counts), "total", client_commands, "billed", billed)
    # Pin the numbers so a change that adds Redis traffic is noticed (update docs/DEPLOY.md with it).
    assert dict(counts) == EXPECTED_CHAT
    assert (client_commands, billed) == EXPECTED_CHAT_TOTALS


# rate limit EVAL; daily cap INCR + EXPIRE NX; provider gate: GET cooldown, GET breaker, SET breaker,
# chaos GET, then after success GET breaker, SET breaker.
EXPECTED_CHAT = {"EVAL": 1, "INCR": 1, "EXPIRE NX": 1, "GET": 4, "SET": 2}
EXPECTED_CHAT_TOTALS = (9, 13)   # (commands the gateway sends, commands Upstash bills)
