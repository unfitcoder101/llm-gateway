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
