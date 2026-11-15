"""Failover: try providers in order until one answers.

For each provider, in order:
  1. Ask the gate whether to skip it (cooling down after a 429, breaker open, ...).
  2. Call it. What happens next depends on the error kind (core/errors.py):
       ok                    -> stop, return this answer
       timeout/server_error  -> retry the SAME provider up to `retries` times with
                                exponential backoff + jitter, then move on
       rate_limited (429)    -> no retry; tell the gate to cool down for Retry-After;
                                move on
       auth (401/403)        -> STOP. Our key is wrong; failing over would hide it.
       bad_request (4xx)     -> STOP. The request is bad; other providers would fail too.
  3. Report every outcome to the gate so it can track provider health.
If every provider fails, provider=None and the API answers 503.
"""
import asyncio
import random
import time
from dataclasses import dataclass, field

from core.errors import AUTH, BAD_REQUEST, RATE_LIMITED, SERVER_ERROR, TIMEOUT, ProviderError

RETRYABLE = {TIMEOUT, SERVER_ERROR}
STOP = {AUTH, BAD_REQUEST}


@dataclass
class Attempt:
    provider: str
    outcome: str            # "ok", an error kind, or "skipped_<reason>"
    latency_ms: float = 0.0
    status: int | None = None


@dataclass
class RouteResult:
    provider: str | None = None       # who answered (None = nobody)
    response: dict | None = None
    attempts: list[Attempt] = field(default_factory=list)
    stopped: Attempt | None = None    # set when an auth / bad-request error stopped routing

    @property
    def failovers(self) -> int:
        """How many times we moved on to another provider after really calling one."""
        called = []
        for a in self.attempts:
            if not a.outcome.startswith("skipped") and (not called or called[-1] != a.provider):
                called.append(a.provider)
        return max(0, len(called) - 1)


class Cooldowns:
    """Simplest gate: remembers 'do not call X until time T' after a 429."""

    def __init__(self, clock=time.monotonic, default_s: float = 10.0):
        self.clock = clock
        self.default_s = default_s
        self.until: dict[str, float] = {}

    async def skip_reason(self, name: str) -> str | None:
        return "cooldown" if self.clock() < self.until.get(name, 0) else None

    async def record(self, name: str, outcome: str, retry_after: float | None = None):
        if outcome == RATE_LIMITED:
            self.until[name] = self.clock() + (retry_after if retry_after is not None
                                               else self.default_s)


def backoff_delay(attempt: int, base: float) -> float:
    """attempt 0 -> base..2*base, attempt 1 -> 2*base..3*base, ... (jitter spreads retries)."""
    return base * (2 ** attempt) + random.uniform(0, base)


async def _call_once(provider, body) -> tuple[dict | None, Attempt, float | None]:
    start = time.perf_counter()
    try:
        resp = await provider.chat(body)
        return resp, Attempt(provider.name, "ok", _ms(start)), None
    except ProviderError as e:
        return None, Attempt(provider.name, e.kind, _ms(start), e.status), e.retry_after
    except Exception:  # a bug in a provider must not take the gateway down
        return None, Attempt(provider.name, SERVER_ERROR, _ms(start)), None


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


async def route(providers, body: dict, gate=None, retries: int = 1,
                backoff_base_s: float = 0.2, sleep=asyncio.sleep) -> RouteResult:
    result = RouteResult()
    for provider in providers:
        if gate and (reason := await gate.skip_reason(provider.name)):
            result.attempts.append(Attempt(provider.name, f"skipped_{reason}"))
            continue

        for attempt_no in range(retries + 1):
            resp, attempt, retry_after = await _call_once(provider, body)
            result.attempts.append(attempt)
            if gate:
                await gate.record(provider.name, attempt.outcome, retry_after)

            if resp is not None:
                result.provider, result.response = provider.name, resp
                return result
            if attempt.outcome in STOP:
                result.stopped = attempt
                return result
            if attempt.outcome not in RETRYABLE or attempt_no == retries:
                break  # 429 or out of retries -> next provider
            await sleep(backoff_delay(attempt_no, backoff_base_s))
    return result
