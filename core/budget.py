"""Per-tenant daily token and cost budgets.

Flow for one request:
  reserve()  BEFORE calling a provider: atomically take the worst-case tokens (prompt estimate
             + max_tokens) and worst-case cost. If either is over the limit: nothing is taken and
             the caller answers 429 with remaining-budget headers.
  settle()   AFTER the answer: refund the difference between the reservation and what was
             really used (or charge the extra if we under-estimated).
  release()  if no provider answered: refund everything.
Why reserve instead of check-then-charge: with concurrent requests, "check, call, charge" lets
all of them pass the check and overspend. An atomic reservation cannot (tests/test_budget.py).
Cost is stored as integer micro-dollars so Redis INCRBY stays exact. Limits of 0 mean unlimited.
Prices are config, not quotes (core/cost.py).
"""
from dataclasses import dataclass

DAY_S = 86_400
MICRO = 1_000_000


@dataclass
class Reservation:
    tenant: str
    day: int
    tokens: int
    usd_micro: int
    active: bool = True


@dataclass
class BudgetDenied:
    tenant: str
    reason: str            # "tokens" | "usd"
    tokens_left: int | None
    usd_left: float | None
    retry_after_s: int


class BudgetManager:
    def __init__(self, store, daily_tokens: int = 0, daily_usd: float = 0.0,
                 overrides: dict[str, tuple[int, float]] | None = None):
        self.store = store
        self.daily_tokens = daily_tokens
        self.daily_usd_micro = int(daily_usd * MICRO)
        self.overrides = overrides or {}

    def limits(self, tenant: str) -> tuple[int, int]:
        if tenant in self.overrides:
            tok, usd = self.overrides[tenant]
            return tok, int(usd * MICRO)
        return self.daily_tokens, self.daily_usd_micro

    @property
    def enabled(self) -> bool:
        return bool(self.daily_tokens or self.daily_usd_micro or self.overrides)

    @staticmethod
    def _keys(tenant: str, day: int) -> tuple[str, str]:
        return f"bud:tok:{tenant}:{day}", f"bud:usd:{tenant}:{day}"

    async def remaining(self, tenant: str, now: float) -> tuple[int | None, float | None]:
        """(tokens left, usd left); None for a dimension with no limit."""
        lim_tok, lim_usd = self.limits(tenant)
        kt, ku = self._keys(tenant, int(now // DAY_S))
        used_tok = int(await self.store.get_json(kt) or 0)
        used_usd = int(await self.store.get_json(ku) or 0)
        return (max(0, lim_tok - used_tok) if lim_tok else None,
                round(max(0, lim_usd - used_usd) / MICRO, 6) if lim_usd else None)

    async def reserve(self, tenant: str, tokens: int, usd: float,
                      now: float) -> Reservation | BudgetDenied:
        day = int(now // DAY_S)
        lim_tok, lim_usd = self.limits(tenant)
        kt, ku = self._keys(tenant, day)
        usd_micro = int(usd * MICRO)
        ttl = 2 * DAY_S
        ok, _ = await self.store.take(kt, tokens, lim_tok, ttl)
        if ok:
            ok2, _ = await self.store.take(ku, usd_micro, lim_usd, ttl)
            if not ok2:
                await self.store.give_back(kt, tokens)  # all or nothing
        reason = None if ok and ok2 else ("tokens" if not ok else "usd")
        if reason is None:
            return Reservation(tenant, day, tokens, usd_micro)
        left_tok, left_usd = await self.remaining(tenant, now)
        return BudgetDenied(tenant, reason, left_tok, left_usd,
                            max(1, int(DAY_S - now % DAY_S)))

    async def settle(self, res: Reservation, actual_tokens: int, actual_usd: float):
        """Replace the reservation with what was really used."""
        if not res.active:
            return
        res.active = False
        kt, ku = self._keys(res.tenant, res.day)
        actual_micro = int(actual_usd * MICRO)
        for key, reserved, actual in ((kt, res.tokens, actual_tokens),
                                      (ku, res.usd_micro, actual_micro)):
            if actual < reserved:
                await self.store.give_back(key, reserved - actual)
            elif actual > reserved:
                await self.store.take(key, actual - reserved, 0, 2 * DAY_S)  # truthful accounting

    async def release(self, res: Reservation):
        await self.settle(res, 0, 0.0)
