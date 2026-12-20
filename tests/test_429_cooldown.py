"""Diagnosis of the 429_storm experiment: a 429 is handled by the per-provider COOLDOWN (not the breaker).

After one 429 the provider is skipped until Retry-After (or the default cooldown) passes; the breaker
never sees 429s and stays closed. The trace shows one `rate_limited` attempt and then `skipped_cooldown`.
"""
import asyncio

from core.errors import RATE_LIMITED, ProviderError
from experiments.run import Counting, client, settings
from main import create_app
from tests.conftest import HEADERS


class Limited(Counting):
    def __init__(self, name, retry_after=None):
        super().__init__(name)
        self.retry_after = retry_after

    async def chat(self, b):
        self.calls += 1
        raise ProviderError(self.name, RATE_LIMITED, 429, retry_after=self.retry_after)


async def hit(c, i):
    return await c.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": f"q{i}"}]},
                        headers={**HEADERS, "x-request-id": f"r{i}"})


async def test_one_429_parks_the_provider_and_the_breaker_stays_closed():
    a, b = Limited("mock-a"), Counting("mock-b")
    app = create_app(settings(), providers=[a, b])
    async with client(app) as c:
        codes = [(await hit(c, i)).status_code for i in range(30)]
        status = (await c.get("/status")).json()
    assert codes == [200] * 30 and a.calls == 1 and b.calls == 30
    pa = next(p for p in status["providers"] if p["name"] == "mock-a")
    assert pa["breaker"] == "closed" and pa["window_size"] == 0 and pa["rate_limit_left_s"] > 0
    first = app.state.traces.get_request("r0")["attempts"]
    later = app.state.traces.get_request("r5")["attempts"]
    assert [x["outcome"] for x in first] == ["rate_limited", "ok"]
    assert [x["outcome"] for x in later] == ["skipped_cooldown", "ok"]


async def test_retry_after_is_honoured_and_the_provider_is_probed_again_when_it_ends():
    a, b = Limited("mock-a", retry_after=0.2), Counting("mock-b")
    app = create_app(settings(), providers=[a, b])
    async with client(app) as c:
        for i in range(12):
            await hit(c, i)
            await asyncio.sleep(0.05)               # 12 requests over ~0.6 s
    assert 3 <= a.calls <= 5                        # one probe per 0.2 s window, not one per request
