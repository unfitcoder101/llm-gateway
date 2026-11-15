"""FastAPI app: wires settings, providers and routes together.

Run locally:  .venv/bin/uvicorn main:create_app --factory --reload
"""
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from config import Settings
from core.failover import route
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

        result = await route(app.state.providers, body, retries=s.retries_per_provider)
        rid = request.headers["x-request-id"]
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

