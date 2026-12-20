"""YOUR implementation of exercise 4. Read SPEC.md."""
import asyncio
from dataclasses import dataclass, field


@dataclass
class Attempt:
    provider: str
    outcome: str
    status: int | None = None


@dataclass
class RouteResult:
    provider: str | None = None
    response: dict | None = None
    attempts: list[Attempt] = field(default_factory=list)
    stopped: Attempt | None = None


async def route(providers, body, gate=None, retries=1, backoff_base_s=0.2, sleep=asyncio.sleep):
    raise NotImplementedError
