"""FastAPI app: wires settings, providers and routes together.

Run locally:  .venv/bin/uvicorn main:create_app --factory --reload
"""
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from config import Settings
from core.errors import AUTH
from core.breaker import Breaker
from core.failover import route
from core.health import HealthGate, MemoryStore
from core.headers import missing_header, too_long_header
from providers.openai_compat import build_real_providers

log = logging.getLogger("gateway")


def error(status: int, message: str, kind: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": {"type": kind, "message": message}}, status, headers=headers)


def create_app(settings: Settings | None = None, providers: list | None = None) -> FastAPI:
    s = settings or Settings.from_env()
    if providers is None:
        built = build_real_providers(s)
        providers = [built[n] for n in s.provider_order if n in built]

    app = FastAPI(title="Self-Healing LLM Gateway")
    app.state.settings = s
    app.state.providers = providers
    app.state.breaker = Breaker(s.breaker_window, s.breaker_min_samples,
                                s.breaker_failure_ratio, s.breaker_open_s,
                                s.breaker_half_open_probes)
    app.state.gate = HealthGate(MemoryStore(), app.state.breaker)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/ready")
    async def ready():
        if not app.state.providers:
            return JSONResponse({"status": "not ready", "reason": "no providers"}, 503)
        return {"status": "ready", "providers": [p.name for p in app.state.providers]}

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        name = missing_header(request.headers)
        if name:
            return error(400, f"missing required header: {name}", "missing_header")
        name = too_long_header(request.headers)
        if name:
            return error(400, f"header too long: {name}", "bad_header")

        try:
            body = await request.json()
        except ValueError:
            return error(400, "body must be JSON", "bad_request")
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            return error(400, "body must be an object with a 'messages' list", "bad_request")

        rid = request.headers["x-request-id"]
        result = await route(app.state.providers, body, gate=app.state.gate,
                             retries=s.retries_per_provider, backoff_base_s=s.backoff_base_s)

        if result.stopped is not None:
            # 401/403 or a rejected request: do NOT fail over silently.
            a = result.stopped
            if a.outcome == AUTH:
                log.error("provider auth error provider=%s status=%s request_id=%s",
                          a.provider, a.status, rid)
                return error(502, f"provider '{a.provider}' rejected the gateway's "
                             f"credentials ({a.status}); not failing over. Check its API key.",
                             "provider_auth_error", {"x-request-id": rid})
            log.error("provider rejected request provider=%s status=%s request_id=%s",
                      a.provider, a.status, rid)
            return error(502, f"provider '{a.provider}' rejected the request ({a.status})",
                         "provider_rejected_request", {"x-request-id": rid})
        if result.provider is None:
            log.warning("all providers down request_id=%s attempts=%s", rid, result.attempts)
            return JSONResponse({"error": {
                "type": "all_providers_down",
                "message": "no provider could answer; try again shortly",
                "attempts": [a.__dict__ for a in result.attempts],
            }}, 503, headers={"x-request-id": rid})
        return JSONResponse(result.response, headers={
            "x-served-by": result.provider,
            "x-request-id": rid,
        })

    return app

