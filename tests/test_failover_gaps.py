"""Tests added after the Phase 9 mutation run: each one kills a surviving mutant that showed a real gap
(see docs/results/mutation.md). The survivors that are equivalent or need exotic setups are listed there."""
import asyncio

import pytest

from core.errors import SERVER_ERROR, ProviderError
from core.failover import route
from core.protect import HedgeBudget, RetryBudget
from tests.test_failover_details import Raises
from tests.test_protect import BODY, Slow


class Seq:
    """Provider with a script of (delay_s, result_or_exception) per call."""
    is_real = False

    def __init__(self, name, *script):
        self.name, self.script, self.calls = name, list(script), 0

    async def chat(self, body):
        self.calls += 1
        delay, item = self.script.pop(0) if self.script else (0.0, {"ok": self.name})
        await asyncio.sleep(delay)
        if isinstance(item, Exception):
            raise item
        return item


def err(name):
    return ProviderError(name, SERVER_ERROR, 503)


async def test_retries_means_exactly_that_many_extra_calls():
    for retries in (0, 1, 2):
        p = Raises("a", err("a"))
        await route([p], BODY, retries=retries, backoff_base_s=0.0)
        assert p.started == retries + 1, retries


async def test_a_provider_listed_twice_is_tried_once():
    a1, a2 = Raises("a", err("a")), Raises("a", err("a"))
    r = await route([a1, a2], BODY, retries=0, backoff_base_s=0.0)
    assert a1.started + a2.started == 1 and r.provider is None and len(r.attempts) == 1


async def test_default_backoff_base_is_200ms():
    delays = []

    async def spy(d):
        delays.append(d)

    await route([Raises("a", err("a"))], BODY, retries=1, sleep=spy)          # backoff_base_s left at its default
    assert len(delays) == 1 and 0.2 <= delays[0] < 0.4


async def test_retries_denied_counts_every_denial_in_one_request():
    budget = RetryBudget(ratio=0.0, cap=5, start=0.0)
    r = await route([Raises("a", err("a")), Raises("b", err("b"))], BODY, retries=2, retry_budget=budget, backoff_base_s=0.0)
    assert r.retries_denied == 2                                                # one denial per provider, not "1"


async def test_a_retry_is_never_hedged():
    """Hedging only applies to the first attempt on a provider. A retry that is slow must wait for itself."""
    a = Seq("a", (0.0, err("a")), (0.15, {"from": "a"}))
    b = Seq("b", (0.0, {"from": "b"}))
    r = await route([a, b], BODY, retries=1, backoff_base_s=0.0, hedge_after_s=0.03, hedge_budget=HedgeBudget(0.0, 5, 5))
    assert r.provider == "a" and r.hedges == 0 and b.calls == 0


async def test_cancelling_a_route_that_has_not_hedged_yet_cancels_the_primary_cleanly():
    slow = Slow("a", 5)
    task = asyncio.ensure_future(route([slow, Slow("b", 5)], BODY, hedge_after_s=10, hedge_budget=HedgeBudget(0.0, 5, 5)))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):                                  # not an AttributeError from a None task
        await task
    assert slow.cancelled == 1


async def test_bad_output_and_generic_errors_record_how_long_the_call_took():
    class Junk(Slow):
        async def chat(self, body):
            await asyncio.sleep(0.03)
            return {"choices": [{"message": {"content": "not json"}}]}

    r = await route([Junk("j")], BODY, retries=0, validator=lambda resp: (False, "not valid JSON"))
    a = r.attempts[0]
    assert a.outcome == "bad_output" and a.detail == "not valid JSON" and a.latency_ms >= 25

    r = await route([Raises("c", RuntimeError("bug"), 0.03)], BODY, retries=0)
    assert r.attempts[0].outcome == SERVER_ERROR and r.attempts[0].latency_ms >= 25
