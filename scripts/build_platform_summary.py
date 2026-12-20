"""Build the static, public-safe JSON the frontend "platform" tab shows.

Reads ONLY saved result files in docs/results/ (nothing is computed or invented here) and writes
frontend/public/platform-summary.json. Every section carries the source file, git SHA and label of
the run it came from. Re-run after producing new results:   python scripts/build_platform_summary.py
"""
import json
from pathlib import Path

R = Path("docs/results")
OUT = Path("frontend/public/platform-summary.json")


def load(name):
    return json.loads((R / name).read_text())


def main():
    ev = load("evals-replay-baseline.json")
    worse = load("evals-replay-worse.json")
    bench = load("bench-mock-r3-contracts.json")
    route = load("routing-synthetic.json")
    sem_t, sem_l = load("semantic-sweep-trigram.json"), load("semantic-sweep-local.json")
    guard = load("guardrails-eval.json")
    exps = load("experiments.json")
    out = {
        "note": "Every number comes from a saved run in docs/results/. All runs are simulated (mock providers or synthetic cassettes) on one local machine. None says anything about real model quality.",
        "eval": {"source": "docs/results/evals-replay-baseline.json", "label": ev["meta"]["label"],
                 "overall": ev["summary"]["overall"], "per_category": ev["summary"]["per_category"],
                 "regression_gate_demo": {"worse_variant_overall": worse["summary"]["overall"],
                                          "source": "docs/results/evals-replay-worse.json"}},
        "bench": {"source": "docs/results/bench-mock-r3-contracts.json", "label": bench["meta"]["label"],
                  "repeats": bench["meta"]["repeats"], "tasks": bench["meta"]["tasks"],
                  "scenarios": {s: {"off": m["protections_off"]["pass_rate"], "on": m["protections_on"]["pass_rate"]}
                                for s, m in bench["summary"].items()}},
        "routing": {"source": "docs/results/routing-synthetic.json", "label": route["meta"]["label"],
                    "assumptions": route["meta"]["assumptions"], "rows": route["summary"]},
        "cache": {"source": "docs/results/semantic-sweep-*.json", "label": sem_l["label"],
                  "embedders": {"trigram-hash": sem_t["rows"], "local all-MiniLM-L6-v2": sem_l["rows"]}},
        "guardrails": {"source": "docs/results/guardrails-eval.json", "label": guard["label"],
                       "groups": {k: {"n": v["n"], "flagged": v["flagged"]} for k, v in guard["groups"].items()}},
        "experiments": {"source": "docs/results/experiments.json", "git_sha": exps["git_sha"],
                        "verdicts": {k: {"title": v["title"], "verdict": v["verdict"]} for k, v in exps["results"].items()}},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1))
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
