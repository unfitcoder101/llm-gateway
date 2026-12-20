"""Runnable companion to docs/WALKTHROUGH.md. Everything here is SIMULATED: mock providers, in-process, local.

    python -m scripts.walkthrough normal      # (a) one request, start to finish
    python -m scripts.walkthrough failover    # (b) provider down -> second provider answers
    python -m scripts.walkthrough stream      # (c) a stream that breaks mid-way
    python -m scripts.walkthrough agent       # (d) an agent run that fails, then is diagnosed

Nothing is printed that is not read from the app's own responses or trace store; no numbers are made up.
"""
import asyncio
import json
import sys

import httpx

from config import Settings
from main import create_app
from providers.mock import MockProvider

H = {"x-tenant": "walk", "x-feature": "tour", "x-request-id": "walk-1"}
ADMIN = {"authorization": "Bearer walk-admin"}
BODY = {"messages": [{"role": "user", "content": "Say hello"}]}


def make():
    s = Settings(redis_url="", admin_token="walk-admin", trace_db=":memory:", mock_latency_s=0.0,
                 mock_chunk_delay_s=0.0, backoff_base_s=0.01, rate_limit_per_min=10**6, daily_cap=10**6,
                 stream_idle_timeout_s=1.0, stream_ttft_timeout_s=1.0)
    app = create_app(s, providers=[MockProvider("mock-a", latency_s=0.0), MockProvider("mock-b", latency_s=0.0)])
    return app, httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://walk", timeout=10)


def show(title: str, data) -> None:
    print(f"\n--- {title}")
    print(data if isinstance(data, str) else json.dumps(data, indent=1, default=str))


def headers_of(r: httpx.Response) -> dict:
    return {k: v for k, v in r.headers.items() if k.startswith("x-") or k == "retry-after"}


async def trace_of(client, rid: str) -> dict:
    t = (await client.get(f"/trace/{rid}", headers=ADMIN)).json()
    return {k: t[k] for k in ("status", "served_by", "error_type", "ttft_ms", "attempts", "latency_ms") if k in t}


async def normal() -> None:
    app, c = make()
    async with c:
        r = await c.post("/v1/chat/completions", headers=H, json=BODY)
        show("HTTP status", r.status_code)
        show("response headers the gateway adds", headers_of(r))
        show("reply text", r.json()["choices"][0]["message"]["content"])
        show("what the trace recorded (served_by, attempts)", await trace_of(c, "walk-1"))


async def failover() -> None:
    app, c = make()
    async with c:
        await c.post("/chaos/mock-a?mode=fail")
        r = await c.post("/v1/chat/completions", headers=H, json=BODY)
        show("HTTP status (mock-a is failing on purpose, SIMULATED)", r.status_code)
        show("response headers", headers_of(r))
        show("trace: every attempt, in order", await trace_of(c, "walk-1"))
        for i in range(2, 8):                                   # keep failing until the breaker opens
            await c.post("/v1/chat/completions", headers={**H, "x-request-id": f"walk-{i}"}, json=BODY)
        st = (await c.get("/status", headers=H)).json()
        show("breaker state per provider after 7 requests", {p["name"]: p.get("breaker") for p in st["providers"]})
        r = await c.post("/v1/chat/completions", headers={**H, "x-request-id": "walk-8"}, json=BODY)
        show("request 8: what the trace says about mock-a now", (await trace_of(c, "walk-8"))["attempts"])


async def stream() -> None:
    app, c = make()
    async with c:
        await c.post("/chaos/mock-a?mode=break")
        async with c.stream("POST", "/v1/chat/completions", headers=H, json={**BODY, "stream": True}) as r:
            show("HTTP status (already committed before the break)", r.status_code)
            show("served by", r.headers.get("x-served-by"))
            lines = [ln async for ln in r.aiter_lines() if ln.strip()]
        show("the SSE events the client saw (last 3)", "\n".join(lines[-3:]))
        show("what the trace says (note error_type, and that attempts only cover getting the FIRST chunk)", await trace_of(c, "walk-1"))


async def agent() -> None:
    from core.demo import run_demo
    run = await run_demo("copy-1", "provider_down", protections=False)
    show("agent run, protections OFF, provider down (SIMULATED)", {k: run[k] for k in ("passed", "reason", "error", "steps_taken")})
    d = run["diagnosis"]
    show("first OBSERVED failure", d["first_observed_failure"] and {k: d["first_observed_failure"][k] for k in ("step", "kind", "summary")})
    show("INFERRED causes (never confirmed)", [{"cause": i["cause"], "confidence": i["confidence"], "confirmed": i["confirmed"]} for i in d["inferred_causes"]])
    run2 = await run_demo("copy-1", "provider_down", protections=True)
    show("same run with protections ON", {k: run2[k] for k in ("passed", "reason", "error", "steps_taken")})


SCENES = {"normal": normal, "failover": failover, "stream": stream, "agent": agent}


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in SCENES:
        print(__doc__)
        return 2
    asyncio.run(SCENES[sys.argv[1]]())
    return 0


if __name__ == "__main__":
    sys.exit(main())
