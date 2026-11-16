"""Shared test helpers.

FakeProvider is a tiny scripted provider used only in tests. Each call pops the
next item from `script`: either a dict (success) or an Exception (raised).
"""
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
