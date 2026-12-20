"""Failover: try providers in order until one answers.

For each provider, in order:
  1. Ask the gate (core/health.py) whether to skip it: cooling down after a 429,
     or circuit breaker open.
  2. Call it. What happens next depends on the error kind (core/errors.py):
       ok                    -> stop, return this answer
       timeout/server_error  -> retry the SAME provider up to `retries` times with
                                exponential backoff + jitter, then move on
       rate_limited (429)    -> no retry; tell the gate to cool down for Retry-After;
                                move on
       auth (401/403)        -> STOP. Our key is wrong; failing over would hide it.
       bad_request (4xx)     -> STOP. The request is bad; other providers would fail too.
  3. Report every outcome to the gate so it can track provider health.
  4. Optional protections (all off unless passed in; see core/protect.py):
       limiter       - a provider already at its concurrency limit is skipped ("skipped_overloaded")
       retry_budget  - a retry is only allowed while the retry budget has tokens
       hedge_after_s - if a call is still running after this long, start ONE speculative call to
                       the next healthy provider; the first success wins, the loser is cancelled
If every provider fails, provider=None and the API answers 503.
"""
import asyncio
import random
import time
from dataclasses import dataclass, field

from core.errors import AUTH, BAD_OUTPUT, BAD_REQUEST, SERVER_ERROR, TIMEOUT, ProviderError

RETRYABLE = {TIMEOUT, SERVER_ERROR}
STOP = {AUTH, BAD_REQUEST}
HEDGE_CANCELLED = "hedge_cancelled"


@dataclass
class Attempt:
    provider: str
    outcome: str            # "ok", an error kind, or "skipped_<reason>"
    latency_ms: float = 0.0
    status: int | None = None
    detail: str = ""        # why (only set for bad_output: the contract violation)


@dataclass
class RouteResult:
    provider: str | None = None       # who answered (None = nobody)
    response: dict | None = None
    attempts: list[Attempt] = field(default_factory=list)
    stopped: Attempt | None = None    # set when an auth / bad-request error stopped routing
    hedges: int = 0                   # speculative second calls started
    hedge_wins: int = 0               # ...that answered first
    retries_denied: int = 0           # retries refused by the retry budget
    shed: int = 0                     # providers skipped because they were at their limit
    escalated: str | None = None      # cascade routing: why the cheap tier's answer was rejected

    @property
    def bad_output_only(self) -> bool:
        """Nobody answered and at least one provider answered with an invalid output."""
        return self.provider is None and self.stopped is None and any(a.outcome == BAD_OUTPUT for a in self.attempts)

    @property
    def failovers(self) -> int:
        """How many times we moved on to another provider after really calling one."""
        called: list[str] = []
        for a in self.attempts:
            if a.outcome.startswith("skipped") or a.outcome == HEDGE_CANCELLED:
                continue
            if not called or called[-1] != a.provider:
                called.append(a.provider)
        return max(0, len(called) - 1)

    @property
    def all_shed(self) -> bool:
        """Nobody answered and every provider was skipped for overload: answer 503 + Retry-After."""
        return self.provider is None and self.stopped is None and bool(self.attempts) and all(
            a.outcome in ("skipped_overloaded",) for a in self.attempts)


def backoff_delay(attempt: int, base: float) -> float:
    """attempt 0 -> base..2*base, attempt 1 -> 2*base..3*base, ... (jitter spreads retries)."""
    return base * (2 ** attempt) + random.uniform(0, base)


async def _call_once(provider, body, timeout_s, validator=None) -> tuple[dict | None, Attempt, float | None]:
    start = time.perf_counter()
    try:
        # Our own deadline on top of the HTTP client's: covers providers that
        # don't use HTTP (the mock) and slow responses that trickle in.
        resp = await asyncio.wait_for(provider.chat(body), timeout_s)
        if validator is not None:
            ok, why = validator(resp)
            if not ok:   # HTTP 200 but the answer breaks the caller's contract: a failed call, not a success
                return None, Attempt(provider.name, BAD_OUTPUT, _ms(start), detail=why), None
        return resp, Attempt(provider.name, "ok", _ms(start)), None
    except TimeoutError:
        return None, Attempt(provider.name, TIMEOUT, _ms(start)), None
    except ProviderError as e:
        return None, Attempt(provider.name, e.kind, _ms(start), e.status), e.retry_after
    except asyncio.CancelledError:
        raise  # a cancelled call (hedge loser, client gone) must stay cancelled
    except Exception:  # a bug in a provider must not take the gateway down
        return None, Attempt(provider.name, SERVER_ERROR, _ms(start)), None


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


async def _guarded_call(provider, body, timeout_s, limiter, validator=None):
    """_call_once that always gives its concurrency slot back, even when cancelled."""
    try:
        return await _call_once(provider, body, timeout_s, validator)
    finally:
        if limiter:
            limiter.release(provider.name)


async def _cancel(task: asyncio.Task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)  # wait until it has really stopped


async def _pick_backup(providers, after_idx, tried, gate, limiter, result):
    """Next healthy, non-full provider after `after_idx` that we have not used yet."""
    for p in providers[after_idx + 1:]:
        if p.name in tried:
            continue
        if gate and await gate.skip_reason(p.name):
            continue
        if limiter and not limiter.try_acquire(p.name):
            result.shed += 1
            continue
        return p
    return None


async def _record(gate, attempt, retry_after):
    if gate and attempt.outcome != HEDGE_CANCELLED:
        await gate.record(attempt.provider, attempt.outcome, retry_after)


async def _hedged(idx, providers, body, timeout_s, hedge_after_s, hedge_budget, tried, gate,
                  limiter, result, validator=None):
    """Attempt 0 on providers[idx], plus an optional speculative call to a backup provider.

    Returns (resp, attempts, retry_afters, winner). `winner` is the provider that answered, or None.
    The loser of a hedge race is cancelled (really stopped, so its HTTP call is closed) and logged
    as HEDGE_CANCELLED. Its outcome is NOT fed to the breaker: a cancelled call proves nothing.
    """
    provider = providers[idx]
    primary = asyncio.ensure_future(_guarded_call(provider, body, timeout_s, limiter, validator))
    second: asyncio.Task | None = None
    try:
        done, _ = await asyncio.wait({primary}, timeout=hedge_after_s)
        if done:
            resp, att, ra = primary.result()
            return resp, [att], {att.provider: ra}, provider if resp is not None else None
        backup = await _pick_backup(providers, idx, tried, gate, limiter, result)
        if backup is not None and hedge_budget is not None and not hedge_budget.try_spend():
            if limiter:
                limiter.release(backup.name)  # we took a slot but will not use it
            backup = None
        if backup is None:
            resp, att, ra = await primary
            return resp, [att], {att.provider: ra}, provider if resp is not None else None
        result.hedges += 1
        tried.add(backup.name)
        second = asyncio.ensure_future(_guarded_call(backup, body, timeout_s, limiter, validator))
        owner = {primary: provider, second: backup}
        pending, attempts, ras = {primary, second}, [], {}
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                resp, att, ra = t.result()
                attempts.append(att)
                ras[att.provider] = ra
                if resp is None:
                    continue
                for loser in pending:
                    await _cancel(loser)
                    attempts.append(Attempt(owner[loser].name, HEDGE_CANCELLED))
                if owner[t] is backup:
                    result.hedge_wins += 1
                return resp, attempts, ras, owner[t]
        return None, attempts, ras, None
    except asyncio.CancelledError:
        for task in (primary, second):
            if task is not None and not task.done():
                await _cancel(task)
        raise


async def route(providers, body: dict, gate=None, retries: int = 1,
                backoff_base_s: float = 0.2, sleep=asyncio.sleep,
                call_timeout_s: float | None = None, limiter=None, retry_budget=None,
                hedge_after_s: float | None = None, hedge_budget=None, validator=None) -> RouteResult:
    result = RouteResult()
    tried: set[str] = set()
    for budget in (retry_budget, hedge_budget):
        if budget:
            budget.earn()
    for idx, provider in enumerate(providers):
        if provider.name in tried:
            continue
        if gate and (reason := await gate.skip_reason(provider.name)):
            result.attempts.append(Attempt(provider.name, f"skipped_{reason}"))
            continue
        tried.add(provider.name)

        for attempt_no in range(retries + 1):
            if limiter and not limiter.try_acquire(provider.name):
                result.attempts.append(Attempt(provider.name, "skipped_overloaded"))
                result.shed += 1
                break
            # route() took a concurrency slot; _guarded_call gives it back when the call ends.
            if attempt_no == 0 and hedge_after_s:
                resp, attempts, retry_afters, winner = await _hedged(
                    idx, providers, body, call_timeout_s, hedge_after_s, hedge_budget, tried,
                    gate, limiter, result, validator)
            else:
                resp, att, ra = await _guarded_call(provider, body, call_timeout_s, limiter, validator)
                attempts, retry_afters = [att], {provider.name: ra}
                winner = provider if resp is not None else None
            result.attempts.extend(attempts)
            for a in attempts:
                await _record(gate, a, retry_afters.get(a.provider))
            if winner is not None:
                result.provider, result.response = winner.name, resp
                return result
            if stop := next((a for a in attempts if a.outcome in STOP), None):
                result.stopped = stop
                return result
            mine = next((a for a in attempts if a.provider == provider.name), attempts[0])
            if mine.outcome not in RETRYABLE or attempt_no == retries:
                break  # 429 or out of retries -> next provider
            if retry_budget and not retry_budget.try_spend():
                result.retries_denied += 1
                break  # budget empty: do not retry, move on
            await sleep(backoff_delay(attempt_no, backoff_base_s))
    return result
