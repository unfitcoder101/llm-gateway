"""The chat request pipeline: everything between "request arrives" and "response leaves".

Order of steps (each can end the request early):
  1  required headers, run headers          -> 400
  2  tenant identity (optional TENANT_KEYS) -> 401 / 403
  3  per-IP sliding-window rate limit       -> 429
  4  body parse, size clamps, tools policy  -> 400 / 413
  5  idempotency claim (non-streaming)      -> replay / 422 / 409
  6  tenant budget reservation              -> 429 + remaining-budget headers
  7  global daily cap                       -> 429
  8  pick providers (public = mocks only)
  9  route: failover + breaker + limits + retry budget + hedging (+ coalescing),
     or open an SSE stream (failover only before the first chunk)
  10 settle budget, write trace, store idempotent response, metrics
"""
import asyncio
import json
import logging
import time
from dataclasses import dataclass

from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from core.auth import tenant_identity_problem
from core.budget import BudgetDenied, BudgetManager, Reservation
from core.coalesce import Coalescer, request_fingerprint
from core.cost import cost_usd, estimate_tokens, usage_of
from core.errors import AUTH
from core.failover import route
from core.headers import missing_header, run_headers, too_long_header
from core.idempotency import Idempotency
from core.protect import ConcurrencyLimiter, HedgeBudget, RetryBudget
from core.redact import prompt_hash, prompt_text, redact, snippet
from core.safety import clamp_body, client_ip, daily_cap_wait, rate_limit_wait, real_providers_allowed
from core.sanitize import strip_reasoning
from core.streaming import open_stream, sse_events

log = logging.getLogger("gateway")


def error(status: int, message: str, kind: str, headers: dict | None = None, **extra) -> JSONResponse:
    return JSONResponse({"error": {"type": kind, "message": message, **extra}}, status,
                        headers=headers)


@dataclass
class Ctx:
    """Facts about one request that later steps need."""
    request: Request
    rid: str
    tenant: str
    feature: str
    run_id: str | None
    step: int | None
    body: dict
    trusted: bool
    start: float
    reservation: Reservation | None = None


class Pipeline:
    def __init__(self, settings, store, gate, providers, metrics, traces, clock, recent):
        s = self.s = settings
        self.store, self.gate, self.providers = store, gate, providers
        self.metrics, self.traces, self.clock, self.recent = metrics, traces, clock, recent
        self.budgets = BudgetManager(store, s.tenant_daily_tokens, s.tenant_daily_usd,
                                     s.tenant_budgets)
        self.idem = Idempotency(store)
        self.coalescer = Coalescer()
        self.limiter = ConcurrencyLimiter(s.provider_max_concurrency)
        self.retry_budget = (RetryBudget(ratio=s.retry_budget_ratio, cap=20.0)
                             if s.retry_budget_ratio > 0 else None)
        self.hedge_budget = (HedgeBudget(ratio=s.hedge_budget_ratio, cap=10.0)
                             if s.hedge_after_s > 0 else None)

    # ------------------------------------------------------------------ entry point

    async def chat(self, request: Request) -> Response:
        start = time.perf_counter()
        resp, result = await self._handle(request, start)
        if result is not None or resp.status_code != 200 or not isinstance(resp, StreamingResponse):
            self.metrics.observe_chat(resp.status_code, result, time.perf_counter() - start)
        return resp

    async def _handle(self, request: Request, start: float):
        s, h = self.s, request.headers
        if missing := missing_header(h):
            return error(400, f"missing required header: {missing}", "missing_header"), None
        if too_long := too_long_header(h):
            return error(400, f"header too long: {too_long}", "bad_header"), None
        run_id, step, bad = run_headers(h)
        if bad:
            return error(400, f"invalid header: {bad}", "bad_header"), None
        if problem := tenant_identity_problem(h, s):
            return error(problem[0], problem[2], problem[1]), None
        ip = client_ip(request, s.trust_proxy_headers)
        wait = await rate_limit_wait(self.store, f"chat:{ip}", s.rate_limit_per_min, self.clock())
        if wait is not None:
            return error(429, f"rate limit: {s.rate_limit_per_min} requests per minute per IP",
                         "rate_limited", {"retry-after": str(wait)}), None

        try:
            body = await request.json()
        except ValueError:
            return error(400, "body must be JSON", "bad_request"), None
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            return error(400, "body must be an object with a 'messages' list", "bad_request"), None
        trusted = real_providers_allowed(h.get("authorization"), s)
        wants_stream = body.get("stream") is True
        if body.get("tools") is not None and not trusted:
            return error(400, "'tools' requires a trusted caller (gateway key)", "tools_not_allowed"), None
        safe, problem = clamp_body(body, s, allow_tools=trusted)
        if problem:
            limit = {"input_too_long": f"max {s.max_input_chars} characters",
                     "too_many_messages": "too many messages"}.get(problem, problem)
            return error(413, f"request too large: {limit}", problem), None
        body = safe or {}

        ctx = Ctx(request, h["x-request-id"], h["x-tenant"], h["x-feature"], run_id, step, body,
                  trusted, start)
        idem_key = h.get("idempotency-key")
        if idem_key and wants_stream:
            return error(400, "Idempotency-Key is not supported with stream=true",
                         "idempotency_unsupported"), None

        claim = None
        if idem_key:
            claim = await self.idem.claim(ctx.tenant, idem_key[:128], body)
            if claim.kind == "conflict":
                return error(422, "this Idempotency-Key was already used with a different body",
                             "idempotency_key_reuse"), None
            if claim.kind == "in_progress":
                return error(409, "a request with this Idempotency-Key is still running",
                             "idempotency_in_progress", {"retry-after": "1"}), None
            if claim.kind == "replay":
                self.metrics.idem_replays.inc()
                r = claim.response or {}
                return JSONResponse(r["body"], r["status"], headers={
                    **r["headers"], "x-request-id": ctx.rid, "idempotent-replay": "true"}), None

        try:
            resp, result = await self._guarded(ctx, wants_stream)
        except BaseException:
            if claim is not None:
                await self.idem.abandon(claim)   # cancelled or crashed: let a retry run
            raise
        if claim is not None:
            if resp.status_code == 200 and isinstance(resp, JSONResponse):
                await self.idem.finish(claim, body, {
                    "status": 200, "body": json.loads(bytes(resp.body)),
                    "headers": {k: v for k, v in resp.headers.items()
                                if k in ("x-served-by", "x-cost-estimate-usd", "x-coalesced")}})
            else:
                await self.idem.abandon(claim)   # only successes are replayable
        return resp, result

    async def _guarded(self, ctx: Ctx, wants_stream: bool):
        """Budget + daily cap + provider choice + the actual call."""
        s = self.s
        providers = self.providers if ctx.trusted else [p for p in self.providers if not p.is_real]
        text = prompt_text(ctx.body["messages"])
        est_in, est_out = estimate_tokens(text), ctx.body["max_tokens"]
        if self.budgets.enabled:
            worst = max((cost_usd(getattr(p, "model", "mock"), est_in, est_out) for p in providers),
                        default=0.0)
            r = await self.budgets.reserve(ctx.tenant, est_in + est_out, worst, self.clock())
            if isinstance(r, BudgetDenied):
                self.metrics.budget_denied.labels(r.reason).inc()
                return self._budget_response(ctx, r), None
            ctx.reservation = r
        wait = await daily_cap_wait(self.store, s.daily_cap, self.clock())
        if wait is not None:
            await self._release(ctx)
            return error(429, f"daily demo cap of {s.daily_cap} requests reached", "daily_cap_reached",
                         {"retry-after": str(wait), "x-request-id": ctx.rid}), None
        try:
            if wants_stream:
                return await self._stream(ctx, providers), None
            return await self._complete(ctx, providers)
        except BaseException:
            await self._release(ctx)
            raise

    async def _release(self, ctx: Ctx):
        if ctx.reservation:
            await self.budgets.release(ctx.reservation)

    def _budget_response(self, ctx: Ctx, d: BudgetDenied) -> JSONResponse:
        h = {"retry-after": str(d.retry_after_s), "x-request-id": ctx.rid}
        if d.tokens_left is not None:
            h["x-budget-remaining-tokens"] = str(d.tokens_left)
        if d.usd_left is not None:
            h["x-budget-remaining-usd"] = f"{d.usd_left:.6f}"
        return error(429, f"tenant '{d.tenant}' daily {d.reason} budget exhausted",
                     "budget_exhausted", h)

    # ------------------------------------------------------------------ non-streaming

    async def _complete(self, ctx: Ctx, providers):
        s, body = self.s, ctx.body
        start = time.perf_counter()

        async def work():
            return await route(
                providers, body, gate=self.gate, retries=s.retries_per_provider,
                backoff_base_s=s.backoff_base_s, call_timeout_s=s.call_timeout_s,
                limiter=self.limiter, retry_budget=self.retry_budget,
                hedge_after_s=s.hedge_after_s or None, hedge_budget=self.hedge_budget)

        temp = body.get("temperature")
        coalescible = isinstance(temp, (int, float)) and temp <= s.coalesce_max_temperature
        follower = False
        if coalescible:
            result, follower = await self.coalescer.run(
                request_fingerprint(ctx.tenant, ctx.trusted, body), work)
        else:
            result = await work()
        if follower:
            self.metrics.coalesced.inc()
        else:
            self.metrics.observe_protections(result)

        resp = _respond(result, ctx.rid)
        latency_ms = round((time.perf_counter() - start) * 1000, 1)
        out = _content(result.response)
        tin, tout, _ = usage_of(result.response, prompt_text(body["messages"]), out)
        cost = cost_usd((result.response or {}).get("model", ""), tin, tout) if result.response else 0.0
        if ctx.reservation:
            if result.response:
                await self.budgets.settle(ctx.reservation, tin + tout, cost)
            else:
                await self.budgets.release(ctx.reservation)
            await self._budget_headers(ctx, resp)
        resp.headers["x-cost-estimate-usd"] = f"{cost:.8f}"
        if follower:
            resp.headers["x-coalesced"] = "true"
        await self._trace(ctx, result.provider, resp.status_code, result.attempts, result.failovers,
                          out, tin, tout, cost, latency_ms, None, resp, flags={"coalesced": follower} if follower else None)
        self._remember(ctx, result.provider, resp.status_code, latency_ms, result.failovers, result.attempts)
        return resp, result

    async def _budget_headers(self, ctx: Ctx, resp):
        tok, usd = await self.budgets.remaining(ctx.tenant, self.clock())
        if tok is not None:
            resp.headers["x-budget-remaining-tokens"] = str(tok)
        if usd is not None:
            resp.headers["x-budget-remaining-usd"] = f"{usd:.6f}"

    # ------------------------------------------------------------------ streaming

    async def _stream(self, ctx: Ctx, providers) -> Response:
        s = self.s
        opened = await open_stream(
            providers, ctx.body, gate=self.gate, limiter=self.limiter, retries=s.retries_per_provider,
            backoff_base_s=s.backoff_base_s, ttft_timeout_s=s.stream_ttft_timeout_s)
        attempts = opened.attempts
        if opened.provider is None:
            # Nothing was sent yet, so we can still answer with a normal JSON error.
            from core.failover import RouteResult
            fake = RouteResult(attempts=attempts, stopped=opened.stopped)
            resp = _respond(fake, ctx.rid)
            await self._release(ctx)
            latency = round((time.perf_counter() - ctx.start) * 1000, 1)
            await self._trace(ctx, None, resp.status_code, attempts, 0, "", 0, 0, 0.0, latency, None, resp)
            self._remember(ctx, None, resp.status_code, latency, 0, attempts)
            self.metrics.observe_protections(fake)
            return resp

        async def finish(summary):
            m = self.metrics
            m.streams.labels(summary.outcome).inc()
            if summary.ttft_ms is not None:
                m.stream_ttft.observe(summary.ttft_ms / 1000)
            if summary.outcome in ("interrupted", "stalled"):
                m.stream_interrupted.inc()
            tin = estimate_tokens(prompt_text(ctx.body["messages"]))
            tout = estimate_tokens(summary.text)
            cost = cost_usd(_model_of(providers, summary.provider), tin, tout)
            if ctx.reservation:
                await self.budgets.settle(ctx.reservation, tin + tout, cost)
            latency = round((time.perf_counter() - ctx.start) * 1000, 1)
            status = 200
            err = None if summary.outcome == "ok" else (
                "stream_interrupted" if summary.outcome != "cancelled" else "client_cancelled")
            fakeresp = type("R", (), {"status_code": status, "body": b"{}"})()
            await self._trace(ctx, summary.provider, status, attempts, 0, summary.text, tin, tout, cost,
                              latency, summary.ttft_ms, fakeresp, error_type=err)
            self._remember(ctx, summary.provider, status, latency, 0, attempts, stream=summary.outcome)

        gen = sse_events(
            opened, model="mock" if not _is_real(providers, opened.provider) else _model_of(providers, opened.provider),
            start=ctx.start, idle_timeout_s=s.stream_idle_timeout_s, gate=self.gate,
            limiter=self.limiter, on_chunk=self.metrics.stream_gap.observe, on_finish=finish)
        return StreamingResponse(gen, media_type="text/event-stream", headers={
            "x-served-by": opened.provider, "x-request-id": ctx.rid, "cache-control": "no-cache",
            "x-accel-buffering": "no"})

    # ------------------------------------------------------------------ bookkeeping

    async def _trace(self, ctx, served_by, status, attempts, failovers, out, tin, tout, cost,
                     latency_ms, ttft_ms, resp, error_type=None, flags=None):
        """One trace row. A tracing failure must never fail the user's request."""
        try:
            msgs = ctx.body["messages"]
            if error_type is None and status >= 400:
                error_type = json.loads(resp.body).get("error", {}).get("type")
            rec = {
                "request_id": ctx.rid, "run_id": ctx.run_id, "step": ctx.step, "tenant": ctx.tenant,
                "feature": ctx.feature, "ts": self.clock(), "status": status, "served_by": served_by,
                "route": {"considered": [p.name for p in self.providers], "failovers": failovers},
                "cache": "none", "tokens_in": tin, "tokens_out": tout,
                "tokens_estimated": 1, "cost_usd": cost, "latency_ms": latency_ms, "ttft_ms": ttft_ms,
                "prompt_hash": prompt_hash(msgs), "prompt_snippet": snippet(msgs),
                "prompt_full": prompt_text(msgs) if self.s.trace_full_prompts else None,
                "error_type": error_type,
                "response_snippet": redact(" ".join((out or "").split()))[:80] or None,
                "flags": flags,
            }
            await self.traces.record(rec, [a.__dict__ for a in attempts])
        except Exception:
            log.exception("trace write failed request_id=%s", ctx.rid)

    def _remember(self, ctx, served_by, status, latency_ms, failovers, attempts, stream=None):
        entry = {"ts": self.clock(), "request_id": ctx.rid, "tenant": ctx.tenant,
                 "feature": ctx.feature, "served_by": served_by, "status": status,
                 "latency_ms": latency_ms, "failovers": failovers,
                 "attempts": [a.__dict__ for a in attempts]}
        if stream:
            entry["stream"] = stream
        self.recent.appendleft(entry)


def _content(response: dict | None) -> str:
    if not response:
        return ""
    try:
        return response["choices"][0]["message"].get("content") or ""
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""


def _is_real(providers, name) -> bool:
    return any(p.name == name and p.is_real for p in providers)


def _model_of(providers, name) -> str:
    return next((getattr(p, "model", "mock") for p in providers if p.name == name), "mock")


def _respond(result, rid: str) -> JSONResponse:
    """Turn a RouteResult into the HTTP response."""
    h = {"x-request-id": rid}
    if result.stopped is not None:
        # 401/403 or a rejected request: do NOT fail over silently.
        a = result.stopped
        if a.outcome == AUTH:
            log.error("provider auth error provider=%s status=%s request_id=%s", a.provider, a.status, rid)
            return error(502, f"provider '{a.provider}' rejected the gateway's credentials "
                         f"({a.status}); not failing over. Check its API key.",
                         "provider_auth_error", h)
        log.error("provider rejected request provider=%s status=%s request_id=%s", a.provider, a.status, rid)
        return error(502, f"provider '{a.provider}' rejected the request ({a.status})",
                     "provider_rejected_request", h)

    if result.provider is None:
        if getattr(result, "all_shed", False):
            return error(503, "all providers are at their concurrency limit; retry shortly",
                         "overloaded", {**h, "retry-after": "1"},
                         attempts=[a.__dict__ for a in result.attempts])
        log.warning("all providers down request_id=%s attempts=%s", rid, result.attempts)
        return error(503, "no provider could answer; try again shortly",
                     "all_providers_down", h, attempts=[a.__dict__ for a in result.attempts])

    return JSONResponse(strip_reasoning(result.response),
                        headers={**h, "x-served-by": result.provider})


__all__ = ["Pipeline", "error", "asyncio"]
