"""Failover: try providers in order until one answers.

route() walks the provider list. For each provider:
  - call it
  - success -> stop, return that provider's answer
  - failure -> record the attempt and move to the next provider
If every provider fails, the result has provider=None and the API returns 503.

Every attempt is recorded so /status and the UI can show the failover timeline.
"""
import time
from dataclasses import dataclass, field

from core.errors import SERVER_ERROR, ProviderError


@dataclass
class Attempt:
    provider: str
    outcome: str            # "ok" or an error kind from core/errors.py
    latency_ms: float = 0.0
    status: int | None = None


@dataclass
class RouteResult:
    provider: str | None = None       # who answered (None = nobody)
    response: dict | None = None
    attempts: list[Attempt] = field(default_factory=list)

    @property
    def failovers(self) -> int:
        """How many times we moved on to another provider."""
        names = []
        for a in self.attempts:
            if not names or names[-1] != a.provider:
                names.append(a.provider)
        return max(0, len(names) - 1)


async def _call_once(provider, body) -> tuple[dict | None, Attempt]:
    start = time.perf_counter()
    try:
        resp = await provider.chat(body)
        return resp, Attempt(provider.name, "ok", _ms(start))
    except ProviderError as e:
        return None, Attempt(provider.name, e.kind, _ms(start), e.status)
    except Exception:  # a bug in a provider must not take the gateway down
        return None, Attempt(provider.name, SERVER_ERROR, _ms(start))


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


async def route(providers, body: dict, retries: int = 1) -> RouteResult:
    result = RouteResult()
    for provider in providers:
        resp, attempt = await _call_once(provider, body)
        result.attempts.append(attempt)
        if resp is not None:
            result.provider, result.response = provider.name, resp
            return result
    return result
