"""Coalescing: identical requests that are in flight at the same moment share ONE upstream call.

First caller (the "leader") starts the work as its own asyncio Task. Later identical callers
("followers") just await that task. Each waiter awaits a *shielded* view of the task, so:
  - one client disconnecting cancels only its own wait, never the shared call;
  - when the LAST waiter leaves, the shared task is cancelled (no orphaned provider calls).
Only used for non-streaming requests that are (nearly) deterministic; see main.py.
Scope: one process. Replicas do not coalesce across each other (that needs the cache, Phase 4).
"""
import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")


def request_fingerprint(tenant: str, trusted: bool, body: dict) -> str:
    """Same tenant, same eligibility class and same forwarded body => same fingerprint."""
    canon = json.dumps({"t": tenant, "trusted": trusted, "b": body}, sort_keys=True,
                       ensure_ascii=False, default=str)
    return hashlib.sha256(canon.encode()).hexdigest()


class Coalescer:
    def __init__(self):
        self._inflight: dict[str, asyncio.Task] = {}
        self._waiters: dict[str, int] = {}
        self.shared = 0  # how many requests rode along on someone else's call

    def _drop(self, key: str):
        self._inflight.pop(key, None)

    async def run(self, key: str, work: Callable[[], Awaitable[T]]) -> tuple[T, bool]:
        """Returns (result, was_follower)."""
        follower = key in self._inflight
        if not follower:
            task = asyncio.ensure_future(work())
            self._inflight[key], self._waiters[key] = task, 0
            task.add_done_callback(lambda _t: self._drop(key))
        else:
            self.shared += 1
        task = self._inflight[key]
        self._waiters[key] = self._waiters.get(key, 0) + 1
        try:
            return await asyncio.shield(task), follower
        except asyncio.CancelledError:
            self._waiters[key] -= 1
            if self._waiters[key] <= 0 and not task.done():
                task.cancel()  # nobody is waiting any more
            raise
        finally:
            if task.done():
                self._waiters.pop(key, None)
