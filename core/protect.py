"""Protection against overload and retry storms (per gateway process).

ConcurrencyLimiter: at most N in-flight calls per provider. When full we do NOT queue: we shed,
  i.e. skip the provider instantly (failover to the next) or, if every provider is full, answer
  503 + Retry-After. Queueing would just move the overload into our memory and add latency.
RetryBudget: retries are limited to a fraction of normal traffic. Each first attempt earns
  `ratio` tokens (capped); each retry spends 1. During an outage retries therefore cannot grow
  beyond ~ratio x traffic, so the gateway does not multiply load on a struggling provider.
HedgeBudget: same shape, caps how many speculative second calls we may start.
Both budgets are per process (not shared through Redis): cheap, no extra failure mode.
"""


class ConcurrencyLimiter:
    def __init__(self, max_per_provider: int = 0):
        self.max = max_per_provider        # 0 = unlimited
        self.inflight: dict[str, int] = {}
        self.shed: dict[str, int] = {}

    def try_acquire(self, name: str) -> bool:
        cur = self.inflight.get(name, 0)
        if self.max and cur >= self.max:
            self.shed[name] = self.shed.get(name, 0) + 1
            return False
        self.inflight[name] = cur + 1
        return True

    def release(self, name: str):
        self.inflight[name] = max(0, self.inflight.get(name, 0) - 1)


class TokenBudget:
    """Earn `ratio` per request, spend 1 per extra call, never hold more than `cap`."""

    def __init__(self, ratio: float = 0.2, cap: float = 10.0, start: float | None = None):
        self.ratio, self.cap = ratio, cap
        self.tokens = cap if start is None else start
        self.granted = 0
        self.denied = 0

    def earn(self):
        self.tokens = min(self.cap, self.tokens + self.ratio)

    def try_spend(self) -> bool:
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            self.granted += 1
            return True
        self.denied += 1
        return False


# Aliases that read better where they are used.
RetryBudget = TokenBudget
HedgeBudget = TokenBudget
