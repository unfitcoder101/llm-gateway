"""Shared test helpers.

FakeProvider is a tiny scripted provider used only in tests. Each call pops the
next item from `script`: either a dict (success) or an Exception (raised).
"""
import shutil
import socket
import subprocess
import time

import pytest

from config import Settings

TEST_KEY = "test-gateway-key"
# Default test caller is trusted (has the gateway key) so older tests can reach
# "real" fake providers. Slice 7 tests use PUBLIC_HEADERS for anonymous callers.
PUBLIC_HEADERS = {"x-tenant": "t1", "x-feature": "chat", "x-request-id": "req-1"}
HEADERS = {**PUBLIC_HEADERS, "authorization": f"Bearer {TEST_KEY}"}
BODY = {"model": "any", "messages": [{"role": "user", "content": "hi"}]}


class FakeProvider:
    is_real = False

    def __init__(self, name, script=None):
        self.name = name
        self.script = list(script or [])
        self.calls = 0

    async def chat(self, body):
        self.calls += 1
        item = self.script.pop(0) if self.script else {"ok": self.name}
        if isinstance(item, Exception):
            raise item
        return {"choices": [{"message": {"role": "assistant", "content": str(item)}}]}


@pytest.fixture
def settings():
    # Tests never read .env: fast backoff, no Redis, generous limits, trusted key.
    return Settings(redis_url="", backoff_base_s=0.0, gateway_api_key=TEST_KEY,
                    demo_use_real_providers=True, rate_limit_per_min=100_000,
                    daily_cap=1_000_000)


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
