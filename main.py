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
from core.health import HealthGate, MemoryStore
from core.metrics import Metrics
from core.pipeline import Pipeline, error
from core.prompts import PromptRegistry
from core.proxy_diagnostics import router as proxy_diagnostics_router
from core.safety import client_ip, rate_limit_wait, usage
from core.state import FallbackStore, make_redis_client
from core.trace import TraceStore
from forensics.analyze import analyze_run
from providers.mock import MockProvider
from providers.openai_compat import build_real_providers

log = logging.getLogger("gateway")
RECENT_REQUESTS = 50


def build_providers(s: Settings) -> list:
    """Providers in configured order. Real ones only if their key is set."""
    real = build_real_providers(s)
    out: list = []
    for name in s.provider_order:
        if name in ("mock-replay-cheap", "mock-replay-strong"):
            from providers.replay import MockReplayProvider, load_cassette
            strong = name.endswith("strong")
            path = s.replay_cassette_strong if strong else s.replay_cassette_cheap
            # simulated latency: the strong tier is configured 4x slower than the cheap one
            out.append(MockReplayProvider(name, load_cassette(path),
                                          latency_s=s.mock_latency_s * (4 if strong else 1)))
        elif name == "mock-replay":
            from providers.replay import MockReplayProvider, load_cassette
            out.append(MockReplayProvider(name, load_cassette(s.replay_cassette)))
        elif name.startswith("mock-agent"):
            from providers.mock_agent import MockAgentProvider
            out.append(MockAgentProvider(name, s.mock_agent_seed, s.mock_agent_mistake_rate))
        elif name.startswith("mock"):
            out.append(MockProvider(name, latency_s=s.mock_latency_s,
                                    chunk_delay_s=s.mock_chunk_delay_s))
        elif name in real:
            out.append(real[name])
    return out


def create_app(settings: Settings | None = None, providers: list | None = None,
               clock=time.time) -> FastAPI:
    s = settings or Settings.from_env()
    metrics = Metrics()
    store: FallbackStore | MemoryStore
    if s.redis_url:
        store = FallbackStore(make_redis_client(s.redis_url, s.redis_timeout_s, s.redis_connect_timeout_s),
                              metrics, timeout_s=s.redis_timeout_s, retry_s=s.redis_retry_s,
                              connect_timeout_s=s.redis_connect_timeout_s)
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
        if isinstance(store, FallbackStore):
            await store.warm_up()   # open the (TLS) connection before the first request
        yield
        if isinstance(store, FallbackStore):
            await store.close()
        traces.close()

    app = FastAPI(title="Self-Healing LLM Gateway", lifespan=lifespan)
    app.state.settings = s
    app.include_router(proxy_diagnostics_router)
    app.state.metrics = metrics
    app.state.store = store
    app.state.traces = traces
    app.state.providers = wrapped
    app.state.gate = HealthGate(store, breaker, clock=clock, bad_output_counts=s.bad_output_counts_toward_breaker)
    app.state.chaos = switch
    app.state.recent = deque(maxlen=RECENT_REQUESTS)  # newest first via appendleft

    prompts = PromptRegistry(s.prompt_min_samples, s.prompt_alpha)
    if s.demo_prompts:   # mock-only demo prompts: "[mock:json]" makes the mock answer JSON, "[mock:bad]" prose
        prompts.register("demo-json", "v1", "Answer in JSON only. [mock:json]")
        prompts.register("demo-json", "v2", "Be friendly and chatty. [mock:bad]")
    app.state.prompts = prompts
    pipeline = Pipeline(s, store, app.state.gate, wrapped, metrics, traces, clock, app.state.recent, prompts)
    app.state.pipeline = pipeline

    # Browsers may only call us from allowlisted origins. x-chaos-token is NOT an
    # allowed header, so a web page can never send it (only curl/ops tools can).
    app.add_middleware(
        CORSMiddleware, allow_origins=s.allowed_origins, allow_methods=["GET", "POST"],
        allow_headers=["content-type", "authorization", "x-tenant", "x-feature",
                       "x-request-id", "x-run-id", "x-step", "idempotency-key"],
        expose_headers=["x-served-by", "x-request-id", "retry-after", "x-cost-estimate-usd",
                        "x-budget-remaining-tokens", "x-budget-remaining-usd", "idempotent-replay",
                        "x-coalesced"])

    async def too_many(request, bucket: str):
        """Per-IP rate limit. Returns a 429 response, or None if under the limit."""
        ip = client_ip(request, s.trust_proxy_headers, s.proxy_hops)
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
        modes = await switch.get_modes(names)
        providers_out = []
        for p in app.state.providers:
            providers_out.append({
                "name": p.name,
                "kind": "real" if p.is_real else "mock",
                "chaos": modes[p.name],
                **health[p.name],
            })
        return {"providers": providers_out, "requests": list(app.state.recent),
                "state_backend": getattr(store, "backend", "memory"),
                "usage": await usage(store, client_ip(request, s.trust_proxy_headers, s.proxy_hops), s,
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
        return await pipeline.chat(request)

    app.state.demo_runs = deque(maxlen=20)

    @app.post("/demo/agent-run")
    async def demo_agent_run(request: Request, task: str = "copy-1", scenario: str = "provider_down",
                             protections: str = "on"):
        """Public, mock-only, simulated: run a scripted agent task through a private gateway."""
        from bench.run import SCENARIOS
        from bench.tasks import TASKS
        from core.demo import run_demo
        if limited := await too_many(request, "demo"):
            return limited
        if task not in {t.id for t in TASKS} or scenario not in SCENARIOS or protections not in ("on", "off"):
            return error(400, "unknown task, scenario or protections (on|off)", "bad_request")
        result = await run_demo(task, scenario, protections == "on")
        app.state.demo_runs.appendleft(result)
        return result

    app.state.last_canary = None

    @app.post("/demo/canary")
    async def demo_canary(request: Request):
        """Public, mock-only, simulated: a bad prompt gets a canary slice and is rolled back."""
        from core.demo import run_canary
        if limited := await too_many(request, "demo"):
            return limited
        app.state.last_canary = await run_canary()
        return app.state.last_canary

    @app.get("/public/canary")
    async def public_canary():
        return app.state.last_canary or {"label": "simulated, mock providers", "rolled_back_after_request": None,
                                         "note": "POST /demo/canary to run one"}

    @app.get("/demo/options")
    async def demo_options():
        from bench.run import SCENARIOS
        from bench.tasks import TASKS
        return {"tasks": [{"id": t.id, "description": t.description} for t in TASKS],
                "scenarios": list(SCENARIOS), "label": "simulated, mock providers"}

    @app.get("/public/runs")
    async def public_runs():
        """Recent demo runs (mock data only; nothing from the real trace store)."""
        return {"runs": [{k: r[k] for k in ("id", "task", "scenario", "protections", "passed")}
                         for r in app.state.demo_runs]}

    @app.get("/public/runs/{run_id}")
    async def public_run(run_id: str):
        r = next((r for r in app.state.demo_runs if r["id"] == run_id), None)
        return r if r else error(404, "no such demo run", "not_found")

    def principal(request):
        return authenticate(request.headers, s)

    def deny():
        return error(401, "valid admin or tenant token required", "unauthorized")

    @app.get("/rollouts")
    async def rollouts(request: Request):
        """Prompt canary state (admin only): per-variant counts, rates and the rollback reason."""
        who = principal(request)
        if who is None or who.kind != "admin":
            return deny()
        return {"rollouts": prompts.snapshot()}

    @app.post("/rollouts/{name}")
    async def start_rollout(name: str, request: Request):
        """Admin: start a canary. Body: {stable, candidate, percent}. Promote with {"promote": true}."""
        who = principal(request)
        if who is None or who.kind != "admin":
            return deny()
        try:
            b = await request.json()
            if b.get("promote"):
                prompts.promote(name)
            else:
                prompts.start_rollout(name, str(b["stable"]), str(b["candidate"]), float(b["percent"]))
        except (KeyError, ValueError, TypeError, AttributeError) as e:
            return error(400, f"bad rollout request: {str(e)[:80]}", "bad_request")
        return {"rollouts": prompts.snapshot()}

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
