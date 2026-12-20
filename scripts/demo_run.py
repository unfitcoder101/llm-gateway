"""One agent run for the demo (SIMULATED: mock providers, in-process). Used by scripts/demo.sh.

    python -m scripts.demo_run off  <trace.db>    # protections OFF, mock-agent-a down: the run fails
    python -m scripts.demo_run on   <trace.db>    # protections ON, same fault: the gateway recovers
    python -m scripts.demo_run timeline <trace.db> <run_id>

Run ids are fixed (demo-off / demo-on) so the script can find them again.
"""
import asyncio
import sys
import tempfile

import httpx

from agent.loop import run_agent
from agent.tools import Sandbox
from bench.run import ADMIN, SCENARIOS, make_app, setup, verify
from bench.tasks import TASKS
from core.trace import TraceStore

TASK_ID, SCENARIO = "copy-1", "provider_down"


def timeline(db: str, run_id: str) -> None:
    run = TraceStore(db).get_run(run_id)
    if not run:
        print(f"no run {run_id}")
        return
    print(f"run {run_id}: {len(run['steps'])} step(s)")
    for s in run["steps"]:
        tries = " -> ".join(f"{a['provider']}:{a['outcome']}" for a in s["attempts"]) or "(no provider call)"
        print(f"  step {s['step']}  HTTP {s['status']}  served_by={s['served_by']}  {tries}")
    for e in run.get("events", []):
        print(f"  event at step {e['step']}: {e['kind']}")


async def agent_run(mode: str, db: str) -> int:
    on = mode == "on"
    run_id = "demo-on" if on else "demo-off"
    app = make_app("protections_on" if on else "protections_off", 0, 0.0, trace_db=db)
    task = next(t for t in TASKS if t.id == TASK_ID)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://demo", timeout=30) as client:
        for provider, chaos in SCENARIOS[SCENARIO]["chaos"].items():
            await client.post(f"/chaos/{provider}?mode={chaos}")
        with tempfile.TemporaryDirectory() as root:
            setup(task, root)
            res = await run_agent(client, task.prompt, Sandbox(root), run_id, headers=ADMIN)
            ok, reason = verify(task, root)
        passed = bool(ok and res.finished)
    print(f"RESULT protections {mode.upper()}: {'PASSED' if passed else 'FAILED'} after {res.steps} step(s); "
          f"verifier says: {reason}" + (f"; agent error: {res.error}" if res.error else ""))
    app.state.traces.close()
    return 0


def main() -> int:
    a = sys.argv[1:]
    if len(a) == 2 and a[0] in ("on", "off"):
        return asyncio.run(agent_run(a[0], a[1]))
    if len(a) == 3 and a[0] == "timeline":
        timeline(a[1], a[2])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
