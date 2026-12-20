"""FastAPI app: wires settings, providers and routes together.

Run locally:  .venv/bin/uvicorn main:create_app --factory --reload
"""
import asyncio
import hmac
import json
import logging
import time
from collections import deque
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from config import Settings
from core.auth import authenticate
from core.breaker import Breaker
from core.chaos import MODES, ChaosProvider, ChaosSwitch
from core.cost import MODEL_PRICES, cost_usd, usage_of
from core.errors import AUTH
from core.failover import route
from core.headers import missing_header, run_headers, too_long_header
from core.health import HealthGate, MemoryStore
from core.metrics import Metrics
from core.redact import prompt_hash, prompt_text, redact, snippet
from core.safety import (
    clamp_body,
    client_ip,
    daily_cap_wait,
    rate_limit_wait,
    real_providers_allowed,
    usage,
)
from core.sanitize import strip_reasoning
from core.state import FallbackStore, make_redis_client
from core.trace import TraceStore
from forensics.analyze import analyze_run
from providers.mock import MockProvider
from providers.openai_compat import build_real_providers

log = logging.getLogger("gateway")
RECENT_REQUESTS = 50


def error(status: int, message: str, kind: str, headers: dict | None = None,
          **extra) -> JSONResponse:
    return JSONResponse({"error": {"type": kind, "message": message, **extra}}, status,
                        headers=headers)


def build_providers(s: Settings) -> list:
    """Providers in configured order. Real ones only if their key is set."""
    real = build_real_providers(s)
    out = []
    for name in s.provider_order:
        if name == "mock-replay":
            from providers.replay import MockReplayProvider, load_cassette
            out.append(MockReplayProvider(name, load_cassette(s.replay_cassette)))
        elif name.startswith("mock"):
            out.append(MockProvider(name, latency_s=s.mock_latency_s))
        elif name in real:
            out.append(real[name])
    return out


def create_app(settings: Settings | None = None, providers: list | None = None,
               clock=time.time) -> FastAPI:
    s = settings or Settings.from_env()
    metrics = Metrics()
    if s.redis_url:
        store = FallbackStore(make_redis_client(s.redis_url, s.redis_timeout_s), metrics,
                              timeout_s=s.redis_timeout_s, retry_s=s.redis_retry_s)
    else:
        store = MemoryStore()  # explicitly configured: no Redis, no warnings
    switch = ChaosSwitch(store)
    traces = TraceStore(s.trace_db)
    raw = build_providers(s) if providers is None else providers
    # Every provider is wrapped so the chaos switch can break it on purpose.
    wrapped = [ChaosProvider(p, switch, slow_s=s.chaos_slow_s) for p in raw]

    breaker = Breaker(s.breaker_window, s.breaker_min_samples, s.breaker_failure_ratio,
                      s.breaker_open_s, s.breaker_half_open_probes)

    @asynccontextmanager
    async def lifespan(app):
        yield
        if isinstance(store, FallbackStore):
            await store.close()
        traces.close()

    app = FastAPI(title="Self-Healing LLM Gateway", lifespan=lifespan)
    app.state.settings = s
    app.state.metrics = metrics
    app.state.store = store
    app.state.traces = traces
    app.state.providers = wrapped
    app.state.gate = HealthGate(store, breaker, clock=clock)
    app.state.chaos = switch
    app.state.recent = deque(maxlen=RECENT_REQUESTS)  # newest first via appendleft

    # Browsers may only call us from allowlisted origins. x-chaos-token is NOT an
    # allowed header, so a web page can never send it (only curl/ops tools can).
    app.add_middleware(
        CORSMiddleware, allow_origins=s.allowed_origins, allow_methods=["GET", "POST"],
        allow_headers=["content-type", "authorization", "x-tenant", "x-feature",
                       "x-request-id", "x-run-id", "x-step"],
        expose_headers=["x-served-by", "x-request-id", "retry-after", "x-cost-estimate-usd"])

    async def too_many(request, bucket: str):
        """Per-IP rate limit. Returns a 429 response, or None if under the limit."""
        ip = client_ip(request, s.trust_proxy_headers)
        wait = await rate_limit_wait(store, f"{bucket}:{ip}", s.rate_limit_per_min, clock())
        if wait is None:
            return None
        return error(429, f"rate limit: {s.rate_limit_per_min} requests per minute per IP",
                     "rate_limited", {"retry-after": str(wait)})

    def by_name(name):
        return next((p for p in app.state.providers if p.name == name), None)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/ready")
    async def ready():
        if not app.state.providers:
            return JSONResponse({"status": "not ready", "reason": "no providers"}, 503)
        return {"status": "ready", "providers": [p.name for p in app.state.providers]}

    @app.get("/status")
    async def status(request: Request):
        names = [p.name for p in app.state.providers]
        health = await app.state.gate.snapshot(names)
        providers_out = []
        for p in app.state.providers:
            providers_out.append({
                "name": p.name,
                "kind": "real" if p.is_real else "mock",
                "chaos": await switch.get_mode(p.name),
                **health[p.name],
            })
        return {"providers": providers_out, "requests": list(app.state.recent),
                "state_backend": getattr(store, "backend", "memory"),
                "usage": await usage(store, client_ip(request, s.trust_proxy_headers), s,
                                     clock()),
                "config": {"breaker_open_s": s.breaker_open_s,
                           "real_providers_enabled": s.demo_use_real_providers,
                           "rate_limit_per_min": s.rate_limit_per_min,
                           "daily_cap": s.daily_cap,
                           "chaos_slow_s": s.chaos_slow_s}}

    @app.get("/metrics")
    async def prom_metrics():
        names = [p.name for p in app.state.providers]
        metrics.set_breakers(await app.state.gate.snapshot(names))
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    @app.post("/chaos/{provider}")
    async def chaos(provider: str, request: Request, mode: str = "ok"):
        if limited := await too_many(request, "chaos"):
            return limited
        p = by_name(provider)
        if p is None:
            return error(404, f"unknown provider: {provider}", "not_found")
        if mode not in MODES:
            return error(400, f"mode must be one of {', '.join(MODES)}", "bad_request")
        if p.is_real:
            # Real providers can only be broken by an operator holding CHAOS_TOKEN.
            given = request.headers.get("x-chaos-token", "")
            if not s.chaos_token or not hmac.compare_digest(given, s.chaos_token):
                return error(403, "chaos on a real provider needs a valid x-chaos-token",
                             "forbidden")
        await switch.set_mode(provider, mode)
        log.warning("chaos set provider=%s mode=%s (simulated)", provider, mode)
        return {"provider": provider, "mode": mode}

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        start = time.perf_counter()
        resp, result = await handle_chat(request)
        metrics.observe_chat(resp.status_code, result, time.perf_counter() - start)
        return resp

    async def handle_chat(request: Request):
        """Returns (response, RouteResult or None if rejected before routing)."""
        name = missing_header(request.headers)
        if name:
            return (error(400, f"missing required header: {name}", "missing_header"), None)
        name = too_long_header(request.headers)
        if name:
            return (error(400, f"header too long: {name}", "bad_header"), None)
        run_id, step, bad = run_headers(request.headers)
        if bad:
            return (error(400, f"invalid header: {bad}", "bad_header"), None)
        if limited := await too_many(request, "chat"):
            return (limited, None)

        try:
            body = await request.json()
        except ValueError:
            return (error(400, "body must be JSON", "bad_request"), None)
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            return (error(400, "body must be an object with a 'messages' list",
                          "bad_request"), None)
        body, problem = clamp_body(body, s)
        if problem:
            limit = (f"max {s.max_input_chars} characters" if problem == "input_too_long"
                     else "too many messages")
            return (error(413, f"request too large: {limit}", problem), None)

        rid = request.headers["x-request-id"]
        # Global daily cap, counted only for requests that will reach a provider.
        wait = await daily_cap_wait(store, s.daily_cap, clock())
        if wait is not None:
            return (error(429, f"daily demo cap of {s.daily_cap} requests reached",
                          "daily_cap_reached",
                          {"retry-after": str(wait), "x-request-id": rid}), None)

        # Real providers need the gateway key (and the demo flag); others get mocks only.
        providers = app.state.providers
        if not real_providers_allowed(request.headers.get("authorization"), s):
            providers = [p for p in providers if not p.is_real]

        start = time.perf_counter()
        result = await route(providers, body, gate=app.state.gate,
                             retries=s.retries_per_provider, backoff_base_s=s.backoff_base_s,
                             call_timeout_s=s.call_timeout_s)
        resp = _respond(result, rid)
        latency_ms = round((time.perf_counter() - start) * 1000, 1)
        cost = await _trace(request, body, result, resp, rid, run_id, step, latency_ms)
        resp.headers["x-cost-estimate-usd"] = f"{cost:.8f}"

        app.state.recent.appendleft({
            "ts": clock(),
            "request_id": rid,
            "tenant": request.headers["x-tenant"],
            "feature": request.headers["x-feature"],
            "served_by": result.provider,
            "status": resp.status_code,
            "latency_ms": latency_ms,
            "failovers": result.failovers,
            "attempts": [a.__dict__ for a in result.attempts],
        })
        return resp, result

    async def _trace(request, body, result, resp, rid, run_id, step, latency_ms):
        """Write one trace row. A tracing failure must never fail the user's request."""
        try:
            text = prompt_text(body["messages"])
            out = (result.response or {}).get("choices", [{}])[0].get("message", {}).get(
                "content", "") if result.response else ""
            tin, tout, est = usage_of(result.response, text, out or "")
            model = (result.response or {}).get("model", "")
            rec = {
                "request_id": rid, "run_id": run_id, "step": step,
                "tenant": request.headers["x-tenant"], "feature": request.headers["x-feature"],
                "ts": clock(), "status": resp.status_code, "served_by": result.provider,
                "route": {"considered": [p.name for p in app.state.providers],
                          "failovers": result.failovers},
                "cache": "none", "tokens_in": tin, "tokens_out": tout,
                "tokens_estimated": int(est),
                "cost_usd": cost_usd(model, tin, tout) if model in MODEL_PRICES else 0.0,
                "latency_ms": latency_ms, "prompt_hash": prompt_hash(body["messages"]),
                "prompt_snippet": snippet(body["messages"]),
                "prompt_full": text if s.trace_full_prompts else None,
                "error_type": None if resp.status_code < 400 else
                json.loads(resp.body).get("error", {}).get("type"),
                "response_snippet": redact(" ".join((out or "").split()))[:80] or None,
            }
            await traces.record(rec, [a.__dict__ for a in result.attempts])
            return rec["cost_usd"]
        except Exception:
            log.exception("trace write failed request_id=%s", rid)
            return 0.0

    def principal(request):
        return authenticate(request.headers, s)

    def deny():
        return error(401, "valid admin or tenant token required", "unauthorized")

    @app.get("/trace/{request_id}")
    async def get_trace(request_id: str, request: Request):
        who = principal(request)
        if who is None:
            return deny()
        rec = await asyncio.to_thread(traces.get_request, request_id, who.tenant)
        # Another tenant's trace looks exactly like a missing one (no existence leak).
        if rec is None:
            return error(404, "no such trace", "not_found")
        return rec

    @app.get("/runs")
    async def list_runs(request: Request):
        who = principal(request)
        if who is None:
            return deny()
        return {"runs": await asyncio.to_thread(traces.list_runs, who.tenant)}

    @app.get("/runs/{run_id}")
    async def get_run(run_id: str, request: Request):
        who = principal(request)
        if who is None:
            return deny()
        rec = await asyncio.to_thread(traces.get_run, run_id, who.tenant)
        if rec is None:
            return error(404, "no such run", "not_found")
        return rec

    @app.get("/runs/{run_id}/diagnosis")
    async def run_diagnosis(run_id: str, request: Request):
        who = principal(request)
        if who is None:
            return deny()
        rec = await asyncio.to_thread(traces.get_run, run_id, who.tenant)
        if rec is None:
            return error(404, "no such run", "not_found")
        return analyze_run(rec).to_dict()

    @app.post("/runs/{run_id}/events")
    async def add_event(run_id: str, request: Request):
        """Agents report things the gateway cannot see (tool errors, verifier results)."""
        who = principal(request)
        if who is None:
            return deny()
        try:
            body = await request.json()
            kind, step, detail = str(body["kind"])[:40], int(body["step"]), body.get("detail", {})
        except (ValueError, KeyError, TypeError):
            return error(400, "body needs kind, step (int) and optional detail", "bad_request")
        tenant = who.tenant or request.headers.get("x-tenant", "unknown")
        if len(json.dumps(detail)) > 4000:
            return error(413, "event detail too large", "input_too_long")
        await traces.add_event(run_id, tenant, step, kind, detail, clock())
        return {"ok": True}

    return app


def _respond(result, rid: str) -> JSONResponse:
    """Turn a RouteResult into the HTTP response."""
    h = {"x-request-id": rid}
    if result.stopped is not None:
        # 401/403 or a rejected request: do NOT fail over silently.
        a = result.stopped
        if a.outcome == AUTH:
            log.error("provider auth error provider=%s status=%s request_id=%s",
                      a.provider, a.status, rid)
            return error(502, f"provider '{a.provider}' rejected the gateway's credentials "
                         f"({a.status}); not failing over. Check its API key.",
                         "provider_auth_error", h)
        log.error("provider rejected request provider=%s status=%s request_id=%s",
                  a.provider, a.status, rid)
        return error(502, f"provider '{a.provider}' rejected the request ({a.status})",
                     "provider_rejected_request", h)

    if result.provider is None:
        log.warning("all providers down request_id=%s attempts=%s", rid, result.attempts)
        return error(503, "no provider could answer; try again shortly",
                     "all_providers_down", h, attempts=[a.__dict__ for a in result.attempts])

    return JSONResponse(strip_reasoning(result.response),
                        headers={**h, "x-served-by": result.provider})
