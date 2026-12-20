"""HealthGate: the per-provider 'should I call you?' gate used by failover.

It combines two things, both kept in a key/value store:
  - 429 cooldown:   "cooldown:<provider>" -> unix time until which we skip it
  - circuit breaker: "breaker:<provider>" -> BreakerState as a dict

The store is anything with async get_json / set_json. MemoryStore lives here;
the Redis store with in-memory fallback lives in core/state.py.
Times are wall-clock (time.time) so several gateway instances can share them.
"""
import time

from core.breaker import Breaker, BreakerState
from core.errors import RATE_LIMITED, SERVER_ERROR, TIMEOUT
from core.limiter import window_decide


class MemoryStore:
    """Plain dict store for one process. Keys with a TTL are dropped once expired."""

    def __init__(self):
        self.data: dict = {}
        self.expires: dict = {}  # key -> unix time
        self.windows: dict[str, list[float]] = {}  # sliding-window logs (see core/atomic.py)

    def _purge(self):
        now = time.time()
        for k in [k for k, t in self.expires.items() if t <= now]:
            self.data.pop(k, None)
            self.expires.pop(k, None)

    async def get_json(self, key: str):
        self._purge()
        return self.data.get(key)

    async def get_many_json(self, keys: list[str]) -> list:
        self._purge()
        return [self.data.get(k) for k in keys]

    async def set_json(self, key: str, value, ttl_s: float | None = None):
        self.data[key] = value
        if ttl_s:
            self.expires[key] = time.time() + ttl_s
        else:
            self.expires.pop(key, None)

    async def incr(self, key: str, ttl_s: float) -> int:
        """Add 1 to a counter and return it; the TTL is set on first use."""
        self._purge()
        self.data[key] = self.data.get(key, 0) + 1
        self.expires.setdefault(key, time.time() + ttl_s)
        return self.data[key]

    # ---- atomic primitives (same meaning as the Lua scripts in core/atomic.py) ----
    # No `await` inside these bodies, so asyncio cannot interleave two callers.

    async def sliding_window(self, key: str, limit: int, window_s: float,
                             now: float) -> tuple[bool, float]:
        """Allow at most `limit` events in any `window_s` span. Returns (allowed, retry_after_s)."""
        allowed, log, retry = window_decide(self.windows.get(key, []), limit, window_s, now)
        self.windows[key] = log
        return allowed, retry

    async def window_count(self, key: str, window_s: float, now: float) -> int:
        """Read-only: events currently inside the window (does not count a hit)."""
        return sum(1 for t in self.windows.get(key, []) if t > now - window_s)

    async def take(self, key: str, amount: int, limit: int, ttl_s: float) -> tuple[bool, int]:
        """Reserve `amount` if used+amount <= limit (limit 0 = unlimited). Returns (ok, used)."""
        self._purge()
        cur = int(self.data.get(key, 0))
        if limit > 0 and cur + amount > limit:
            return False, cur
        self.data[key] = cur + amount
        self.expires.setdefault(key, time.time() + ttl_s)
        return True, cur + amount

    async def give_back(self, key: str, amount: int) -> int:
        self._purge()
        if key not in self.data:
            return 0
        self.data[key] = max(0, int(self.data[key]) - amount)
        return self.data[key]

    async def set_nx(self, key: str, value, ttl_s: float) -> bool:
        """Set only if absent. Returns True if we created it (we 'won' the key)."""
        self._purge()
        if key in self.data:
            return False
        await self.set_json(key, value, ttl_s)
        return True

    async def delete(self, key: str):
        self.data.pop(key, None)
        self.expires.pop(key, None)
        self.windows.pop(key, None)


class HealthGate:
    def __init__(self, store, breaker: Breaker, clock=time.time, default_cooldown_s=10.0,
                 bad_output_counts: bool = False):
        self.store = store
        self.breaker = breaker
        self.clock = clock
        self.default_cooldown_s = default_cooldown_s
        self.bad_output_counts = bad_output_counts   # docs/adr/0008-bad-output.md

    async def _get(self, name) -> BreakerState:
        return BreakerState.from_dict(await self.store.get_json(f"breaker:{name}"))

    async def _put(self, name, st: BreakerState):
        await self.store.set_json(f"breaker:{name}", st.to_dict())

    async def skip_reason(self, name: str) -> str | None:
        now = self.clock()
        if now < (await self.store.get_json(f"cooldown:{name}") or 0):
            return "cooldown"
        allowed, st = self.breaker.allow(await self._get(name), now)
        await self._put(name, st)
        return None if allowed else "breaker_open"

    async def record(self, name: str, outcome: str, retry_after: float | None = None):
        now = self.clock()
        if outcome == RATE_LIMITED:
            wait = retry_after if retry_after is not None else self.default_cooldown_s
            await self.store.set_json(f"cooldown:{name}", now + wait, ttl_s=wait + 1)
            return
        # Only provider-health outcomes move the breaker. 401/403/400 are our
        # (or the caller's) fault, and 429 is handled by the cooldown above.
        if outcome == "bad_output":
            # The provider answered (so it is up) but gave an unusable reply. Whether that counts
            # against its health is a policy choice (ADR 0008). When it does not count we record
            # NOTHING: it must not count as a success either.
            if self.bad_output_counts:
                st = self.breaker.record(await self._get(name), False, now)
                await self._put(name, st)
            return
        if outcome == "ok" or outcome in (TIMEOUT, SERVER_ERROR):
            st = self.breaker.record(await self._get(name), outcome == "ok", now)
            await self._put(name, st)

    async def snapshot(self, names) -> dict:
        """State for /status and the UI."""
        now = self.clock()
        out = {}
        names = list(names)
        # one multi-key read for all providers (2 keys each), not 2 reads per provider
        vals = await self.store.get_many_json(
            [k for n in names for k in (f"breaker:{n}", f"cooldown:{n}")])
        for i, name in enumerate(names):
            st = BreakerState.from_dict(vals[2 * i])
            cooldown_until = vals[2 * i + 1] or 0
            out[name] = {
                "breaker": st.state,
                "cooldown_left_s": self.breaker.cooldown_left(st, now),
                "rate_limit_left_s": max(0.0, round(cooldown_until - now, 1)),
                "window_failures": sum(st.window),
                "window_size": len(st.window),
            }
        return out
