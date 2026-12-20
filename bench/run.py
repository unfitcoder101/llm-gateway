"""Run the benchmark: 24 tasks x chaos scenarios x gateway protections ON/OFF x repeats.

    python -m bench.run --repeats 3 --out docs/results/bench-mock

Everything is SIMULATED: the "model" is the scripted mock agent policy (providers/mock_agent.py),
the faults come from the mock chaos switch, and the gateway runs in-process on this machine.
Results show what the gateway's protections do to the plumbing (failover, breaker, hedging), not
anything about real model quality. Raw per-run records are saved next to the summary.

Protections OFF = one provider, no retries, no breaker, no hedging (a naive pass-through).
Protections ON  = two providers, retry + backoff, breaker, hedging, retry budget.
"""
import argparse
import asyncio
import json
import tempfile
import time
from pathlib import Path

import httpx

from agent.loop import run_agent
from agent.tools import Sandbox
from bench.tasks import TASKS, Task, setup, verify
from config import Settings
from evals.run import git_sha, percentile
from evals.stats import bootstrap_ci, mcnemar_exact, mean, paired_bootstrap
from forensics.analyze import analyze_run, group_key
from forensics.export import candidate_for, write_candidates
from main import create_app
from providers.mock_agent import MockAgentProvider

LABEL = "simulated, mock providers, local machine"
ADMIN = {"authorization": "Bearer bench-admin"}
SCENARIOS: dict[str, dict] = {
    "none": {"chaos": {}, "stream": False},
    "provider_down": {"chaos": {"mock-agent-a": "fail"}, "stream": False},
    "flaky_provider": {"chaos": {"mock-agent-a": "flaky"}, "stream": False},
    "provider_slow": {"chaos": {"mock-agent-a": "slow"}, "stream": False},
    "bad_json": {"chaos": {"mock-agent-a": "garble"}, "stream": False},
    "mid_stream_break": {"chaos": {"mock-agent-a": "break"}, "stream": True},
}
MODES = ("protections_off", "protections_on")


def make_app(mode: str, seed: int, mistake_rate: float, trace_db: str = ":memory:"):
    s = Settings(redis_url="", admin_token="bench-admin", trace_db=trace_db, trace_full_prompts=True,
                 rate_limit_per_min=10**9, daily_cap=10**9, max_input_chars=20_000,
                 connect_timeout_s=0.1, read_timeout_s=0.1, chaos_slow_s=0.4, backoff_base_s=0.01,
                 mock_latency_s=0.0, mock_chunk_delay_s=0.0, stream_idle_timeout_s=0.3,
                 stream_ttft_timeout_s=0.3, mock_agent_seed=seed, mock_agent_mistake_rate=mistake_rate)
    names = ["mock-agent-a", "mock-agent-b"]
    if mode == "protections_off":
        names = names[:1]
        s.retries_per_provider = 0
        s.breaker_min_samples = 10**9      # the breaker can never open
        s.enforce_contracts = False        # no output validation either
    else:
        s.retries_per_provider = 1
        s.hedge_after_s = 0.05
        s.retry_budget_ratio = 0.5
    providers = [MockAgentProvider(n, seed, mistake_rate) for n in names]
    return create_app(s, providers=providers)


async def run_one(client, app, task: Task, scenario: str, mode: str, repeat: int, stream: bool) -> dict:
    run_id = f"{scenario}-{mode}-r{repeat}-{task.id}"
    with tempfile.TemporaryDirectory() as root:
        setup(task, root)
        res = await run_agent(client, task.prompt, Sandbox(root), run_id, stream=stream, headers=ADMIN)
        ok, reason = verify(task, root)
    if not res.finished and not res.error:
        res.error = "no final answer"
    if not ok and res.finished and not res.error:        # silent failure: nothing the gateway could see
        await client.post(f"/runs/{run_id}/events", headers=ADMIN, json={
            "kind": "verifier_fail", "step": res.steps, "detail": {"reason": reason}})
    trace = app.state.traces.get_run(run_id) or {"steps": [], "total_cost_usd": 0.0, "run_id": run_id,
                                                 "events": []}
    return {"run_id": run_id, "task": task.id, "kind": task.kind, "scenario": scenario, "mode": mode,
            "repeat": repeat, "passed": bool(ok and res.finished), "reason": reason,
            "steps": res.steps, "tool_errors": res.tool_errors, "bad_outputs": res.bad_outputs,
            "gateway_errors": res.gateway_errors, "error": res.error, "latency_ms": res.latency_ms,
            "tokens_est": res.tokens, "cost_usd": trace["total_cost_usd"], "_trace": trace}


async def run_config(scenario: str, mode: str, repeat: int, mistake_rate: float, concurrency: int):
    app = make_app(mode, seed=repeat, mistake_rate=mistake_rate)
    spec = SCENARIOS[scenario]
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gw", timeout=30) as client:
        for provider, chaos in spec["chaos"].items():
            await client.post(f"/chaos/{provider}?mode={chaos}")
        sem = asyncio.Semaphore(concurrency)

        async def guarded(task):
            async with sem:
                return await run_one(client, app, task, scenario, mode, repeat, spec["stream"])
        return await asyncio.gather(*[guarded(t) for t in TASKS])


def summarize(records: list[dict]) -> dict:
    vals = [1.0 if r["passed"] else 0.0 for r in records]
    lo, hi = bootstrap_ci(vals)
    lat = [r["latency_ms"] for r in records]
    return {"runs": len(records), "pass_rate": round(mean(vals), 4), "ci95": [round(lo, 4), round(hi, 4)],
            "mean_steps": round(mean([r["steps"] for r in records]), 2),
            "latency_ms_p50": percentile(lat, 0.5), "latency_ms_p95": percentile(lat, 0.95),
            "tokens_est_total": sum(r["tokens_est"] for r in records),
            "cost_usd_total": round(sum(r["cost_usd"] for r in records), 6),
            "gateway_error_runs": sum(1 for r in records if r["gateway_errors"])}


def paired(records: list[dict], scenario: str) -> dict:
    """ON vs OFF on the same (task, repeat) pairs."""
    def key(r):
        return (r["task"], r["repeat"])
    off = {key(r): r for r in records if r["scenario"] == scenario and r["mode"] == "protections_off"}
    on = {key(r): r for r in records if r["scenario"] == scenario and r["mode"] == "protections_on"}
    ks = sorted(off.keys() & on.keys())
    a, b = [float(off[k]["passed"]) for k in ks], [float(on[k]["passed"]) for k in ks]
    d, lo, hi = paired_bootstrap(a, b)
    return {"pairs": len(ks), "pass_rate_diff_on_minus_off": round(d, 4), "ci95": [round(lo, 4), round(hi, 4)],
            "mcnemar_p": round(mcnemar_exact([bool(x) for x in a], [bool(x) for x in b]), 5)}


def to_markdown(rep: dict) -> str:
    m = rep["meta"]
    out = [f"# Benchmark: {m['name']}", "", f"- label: **{m['label']}**", f"- command: `{m['command']}`",
           f"- date: {m['date']}  git: {m['git_sha']}  repeats: {m['repeats']}  tasks: {m['tasks']}  "
           f"mock mistake rate: {m['mistake_rate']}", "",
           "| scenario | protections | runs | pass rate | 95% CI | mean steps | p95 latency ms | est. tokens | est. cost USD |",
           "|---|---|---|---|---|---|---|---|---|"]
    for sc in SCENARIOS:
        for mode in MODES:
            s = rep["summary"][sc][mode]
            out.append(f"| {sc} | {mode.split('_')[1]} | {s['runs']} | {s['pass_rate']:.1%} | "
                       f"{s['ci95'][0]:.1%}-{s['ci95'][1]:.1%} | {s['mean_steps']} | {s['latency_ms_p95']} | "
                       f"{s['tokens_est_total']} | {s['cost_usd_total']} |")
    out += ["", "## Paired comparison (same task and repeat, ON minus OFF)", "",
            "| scenario | pairs | pass-rate diff | 95% CI | McNemar p |", "|---|---|---|---|---|"]
    for sc, p in rep["paired"].items():
        out.append(f"| {sc} | {p['pairs']} | {p['pass_rate_diff_on_minus_off']:+.3f} | "
                   f"{p['ci95'][0]:+.3f} to {p['ci95'][1]:+.3f} | {p['mcnemar_p']} |")
    out += ["", "## Forensics on failed runs (first OBSERVED failure group; counts)", ""]
    for g, n in rep["failure_groups"]:
        out.append(f"- {n} x `{g}`")
    out += ["", "Costs are 0 because the providers are mocks; token counts are estimates (~4 chars/token).",
            "Mock policy mistakes are scripted and seeded: this does not measure real model quality."]
    return "\n".join(out) + "\n"


async def main_async(a) -> int:
    records: list[dict] = []
    started = time.time()
    for scenario in SCENARIOS:
        for mode in MODES:
            for repeat in range(a.repeats):
                records += await run_config(scenario, mode, repeat, a.mistake_rate, a.concurrency)
        print(f"  finished scenario {scenario} ({time.time() - started:.0f}s)", flush=True)
    summary = {sc: {mode: summarize([r for r in records if r["scenario"] == sc and r["mode"] == mode])
                    for mode in MODES} for sc in SCENARIOS}
    # forensics on every failed run
    groups: dict[str, int] = {}
    cands: list[dict] = []
    diagnoses: list[dict] = []
    seen_cands: set[tuple] = set()
    for r in records:
        trace = r.pop("_trace")
        if not r["passed"] and trace["steps"]:
            d = analyze_run(trace)
            g = group_key(d)
            if g:
                groups[g] = groups.get(g, 0) + 1
                r["diagnosis"] = {"first_observed_failure": d.first_observed_failure.summary
                                  if d.first_observed_failure else None,
                                  "inferred": [{"cause": i.cause, "confidence": i.confidence,
                                                "confirmed": i.confirmed} for i in d.inferred_causes]}
                c = candidate_for(d, trace)
                # one candidate per (failure group, prompt): 100 identical outages are one lesson
                if c and (c["failure_group"], c["prompt_hash"]) not in seen_cands:
                    seen_cands.add((c["failure_group"], c["prompt_hash"]))
                    cands.append(c)
                if len(diagnoses) < 3 and d.inferred_causes:
                    diagnoses.append(d.to_dict())
    rep = {"meta": {"name": Path(a.out).name, "label": LABEL, "command": "python -m bench.run " + a.cli,
                    "date": time.strftime("%Y-%m-%d %H:%M:%S"), "git_sha": git_sha(),
                    "repeats": a.repeats, "tasks": len(TASKS), "mistake_rate": a.mistake_rate},
           "summary": summary, "paired": {sc: paired(records, sc) for sc in SCENARIOS},
           "failure_groups": sorted(groups.items(), key=lambda kv: -kv[1]),
           "example_diagnoses": diagnoses, "records": records}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out + ".json").write_text(json.dumps(rep, indent=1, default=str))
    Path(a.out + ".md").write_text(to_markdown(rep))
    if a.export_candidates:
        added = write_candidates(cands, a.export_candidates)
        print(f"exported {added} new regression candidates to {a.export_candidates} (needs_human_label)")
    print(to_markdown(rep))
    return 0


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Run the simulated agent benchmark")
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--mistake-rate", type=float, default=0.12)
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--out", required=True)
    p.add_argument("--export-candidates", default="")
    a = p.parse_args(argv)
    a.cli = " ".join(argv or [])
    return a


if __name__ == "__main__":
    import sys
    args = parse_args()
    args.cli = " ".join(sys.argv[1:])
    sys.exit(asyncio.run(main_async(args)))
