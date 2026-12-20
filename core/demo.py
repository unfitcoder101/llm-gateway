"""Public demo of a multi-step agent run. MOCK ONLY, SIMULATED.

POST /demo/agent-run builds a private in-process gateway (own state, own chaos switch, mock agent
providers only), runs one bench task through it with the chosen simulated fault, and returns the trace
plus the forensics diagnosis. Nothing real is touched: no provider key is used, no shared state is
changed, nothing is written to the main trace database. So a public visitor can break "providers"
and watch the gateway recover, without affecting anyone else.
"""
import uuid

import httpx

from forensics.analyze import analyze_run


async def run_demo(task_id: str, scenario: str, protections: bool, seed: int = 0,
                   mistake_rate: float = 0.0) -> dict:
    # imported here: bench.run imports main, and main imports this module's endpoint lazily
    from bench.run import SCENARIOS, make_app, run_one
    from bench.tasks import TASKS

    task = next(t for t in TASKS if t.id == task_id)
    mode = "protections_on" if protections else "protections_off"
    app = make_app(mode, seed, mistake_rate)
    spec = SCENARIOS[scenario]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://demo",
                                 timeout=30) as client:
        for provider, chaos in spec["chaos"].items():
            await client.post(f"/chaos/{provider}?mode={chaos}")
        rec = await run_one(client, app, task, scenario, mode, 0, spec["stream"])
    trace = rec.pop("_trace")
    diag = analyze_run(trace).to_dict() if trace["steps"] else None
    steps = [{"step": s["step"], "status": s["status"], "served_by": s["served_by"],
              "latency_ms": s["latency_ms"], "ttft_ms": s.get("ttft_ms"), "error_type": s["error_type"],
              "attempts": s["attempts"], "prompt_snippet": s["prompt_snippet"],
              "response_snippet": s["response_snippet"]} for s in trace["steps"]]
    return {"id": "demo-" + uuid.uuid4().hex[:8], "label": "simulated, mock providers",
            "task": {"id": task.id, "description": task.description}, "scenario": scenario,
            "protections": "on" if protections else "off", "passed": rec["passed"],
            "reason": rec["reason"], "error": rec["error"], "steps_taken": rec["steps"],
            "steps": steps, "events": trace["events"], "diagnosis": diag}


async def run_canary(requests: int = 120, percent: float = 50.0, min_samples: int = 20) -> dict:
    """Public demo of a bad-prompt canary: MOCK ONLY, SIMULATED. A private gateway serves
    `requests` calls with prompt v1 (answers JSON) and candidate v2 (chatty prose, so invalid JSON)
    and rolls v2 back once the two-proportion test sees it is worse."""
    from config import Settings
    from main import create_app
    from providers.mock import MockProvider

    s = Settings(redis_url="", rate_limit_per_min=10**9, daily_cap=10**9, prompt_min_samples=min_samples,
                 trace_db=":memory:")
    app = create_app(s, providers=[MockProvider("mock", latency_s=0)])
    app.state.prompts.start_rollout("demo-json", "v1", "v2", percent)
    timeline, rolled_at = [], None
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://demo") as c:
        for i in range(requests):
            r = await c.post("/v1/chat/completions", headers={
                "x-tenant": "demo", "x-feature": "canary", "x-request-id": f"canary-{i}",
                "x-prompt": "demo-json", "x-expect-json": "true"},
                json={"messages": [{"role": "user", "content": f"question {i}"}]})
            ro = app.state.prompts.rollouts["demo-json"]
            if ro.status == "rolled_back" and rolled_at is None:
                rolled_at = i + 1
            timeline.append({"i": i + 1, "variant": r.headers["x-prompt-version"].split(":")[1],
                             "guardrail": r.headers["x-guardrail"], "status": ro.status})
    return {"label": "simulated, mock providers", "requests": requests, "percent": percent,
            "rolled_back_after_request": rolled_at, "rollout": app.state.prompts.snapshot()[0],
            "timeline": timeline}
