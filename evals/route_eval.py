"""Routing comparison: always-cheap vs always-strong vs heuristic vs ML router vs cascade.

!!! SYNTHETIC. There are no real models here. Two replay cassettes stand in for a "cheap" and a
"strong" tier. The cheap tier answers correctly with probability CHEAP_OK_EASY on items marked
easy and CHEAP_OK_HARD on items marked hard; the strong tier is right with STRONG_OK everywhere.
"Hard" is assigned by a seeded rule (below) that does NOT read the router's features, but it does
correlate with category, as real difficulty would. All of that is an assumption made up by us.
So the results show how the ROUTING MECHANISM trades cost against pass rate GIVEN those
assumptions. They say nothing about any real model. Costs use tier-equivalent prices from
core/catalog.py (config placeholders: verify before quoting).

    python -m evals.route_eval --build-data            # write ml/data/router_{train,test}.jsonl + cassettes
    python -m evals.route_eval --out docs/results/routing-synthetic [--weights ml/weights/router.json]
The comparison runs on the TEST split only (items the ML router never trained on).
"""
import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import httpx

from config import Settings
from core.catalog import tier_equivalent_cost, tier_of
from core.cost import estimate_tokens
from evals.data import load_items
from evals.scorers import score
from evals.stats import bootstrap_ci
from main import create_app
from providers.replay import request_key

LABEL = "simulated, synthetic cassettes standing in for cheap/strong tiers, local machine"
CHEAP_OK_EASY, CHEAP_OK_HARD, STRONG_OK = 0.97, 0.30, 0.95
OUT_DIR = Path("evals/out")
DATA_DIR = Path("ml/data")


def roll(*parts) -> float:
    h = hashlib.sha256(":".join(map(str, parts)).encode()).digest()
    return int.from_bytes(h[:4], "big") / 2**32


def is_hard(item: dict) -> bool:
    heavy = item["category"] in ("extraction", "instruction_following")
    return roll("hard", item["id"]) < (0.8 if heavy else 0.15)


def split(item: dict) -> str:
    return "test" if roll("split", item["id"]) < 0.3 else "train"


def cheap_ok(item: dict) -> bool:
    return roll("cheap", item["id"]) < (CHEAP_OK_HARD if is_hard(item) else CHEAP_OK_EASY)


def strong_ok(item: dict) -> bool:
    return roll("strong", item["id"]) < STRONG_OK


def build_data():
    from evals.make_cassettes import correct_reply, wrong_reply

    def wrong(it):  # extraction failures: half obviously broken (detectable), half fluent-but-wrong
        if it["category"] == "extraction" and roll("wrongkind", it["id"]) < 0.5:
            return "Sorry, I could not find those fields."
        return wrong_reply(it)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cassettes: dict[str, list] = {"cheap": [], "strong": []}
    sets: dict[str, list] = {"train": [], "test": []}
    for it in load_items():
        key = request_key(it["messages"])
        for tier, ok in (("cheap", cheap_ok(it)), ("strong", strong_ok(it))):
            cassettes[tier].append({"key": key, "content": correct_reply(it) if ok else wrong(it),
                                    "tags": {"item": it["id"], "synthetic": True}})
        sets[split(it)].append({"id": it["id"], "messages": it["messages"], "cheap_ok": cheap_ok(it),
                                "hard": is_hard(it)})
    for tier, recs in cassettes.items():
        (OUT_DIR / f"route-{tier}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    for name, rows in sets.items():
        (DATA_DIR / f"router_{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"train {len(sets['train'])} / test {len(sets['test'])} items; cheap-ok rate "
          f"{sum(r['cheap_ok'] for r in sets['train']) / len(sets['train']):.2f} (train)")


async def run_mode(mode: str, items: list[dict], weights: str, ml_threshold: float, threshold: float,
                   label: str = "") -> dict:
    s = Settings(redis_url="", backoff_base_s=0.0, rate_limit_per_min=10**9, daily_cap=10**9,
                 provider_order=["mock-replay-strong", "mock-replay-cheap"], routing_mode=mode,
                 routing_complexity_threshold=threshold, router_weights=weights if mode == "ml" else "",
                 router_ml_threshold=ml_threshold, trace_db=":memory:",
                 replay_cassette_cheap=str(OUT_DIR / "route-cheap.jsonl"),
                 replay_cassette_strong=str(OUT_DIR / "route-strong.jsonl"),
                 mock_latency_s=0.0, hedge_after_s=0.0)
    app = create_app(s)
    rows = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as c:
        for it in items:
            r = await c.post("/v1/chat/completions", json={"messages": it["messages"], "temperature": 0},
                             headers={"x-tenant": "eval", "x-feature": "route-eval", "x-request-id": f"route-{it['id']}"})
            text = r.json()["choices"][0]["message"]["content"] if r.status_code == 200 else ""
            served = r.headers.get("x-served-by", "")
            tin = estimate_tokens(" ".join(str(m["content"]) for m in it["messages"]))
            cost = tier_equivalent_cost(tier_of(served), tin, estimate_tokens(text)) if served else 0.0
            # a cascade that escalated also paid for the cheap call
            if "escalated" in r.headers.get("x-routing-reason", ""):
                cost += tier_equivalent_cost("cheap", tin, estimate_tokens(text))
            rows.append({"id": it["id"], "passed": bool(score(it, text)["passed"]),
                         "served_by": served, "cost_usd": cost, "reason": r.headers.get("x-routing-reason", "")})
    return {"mode": mode, "label": label or mode, "rows": rows}


def summarize(res: dict) -> dict:
    rows = res["rows"]
    n = len(rows)
    passed = [1.0 if r["passed"] else 0.0 for r in rows]
    lo, hi = bootstrap_ci(passed)
    return {"mode": res["label"], "n": n, "pass_rate": sum(passed) / n, "ci95": [lo, hi],
            "cost_usd": sum(r["cost_usd"] for r in rows),
            "strong_share": sum(1 for r in rows if tier_of(r["served_by"]) == "strong") / n}


def git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build-data", action="store_true")
    ap.add_argument("--out", default="docs/results/routing-synthetic")
    ap.add_argument("--weights", default="ml/weights/router.json")
    ap.add_argument("--threshold", type=float, default=0.35)
    ap.add_argument("--ml-threshold", type=float, default=0.6)
    a = ap.parse_args()
    if a.build_data:
        return build_data()
    test_ids = {json.loads(line)["id"] for line in (DATA_DIR / "router_test.jsonl").read_text().splitlines()}
    items = [it for it in load_items() if it["id"] in test_ids]
    # (label, mode, complexity threshold, ml threshold). Thresholds are SWEPT and shown, not tuned on this split.
    plan = [("always-cheap", "cheap", a.threshold, a.ml_threshold), ("always-strong", "strong", a.threshold, a.ml_threshold)]
    plan += [(f"complexity<{t}", "complexity", t, a.ml_threshold) for t in (0.1, 0.2, 0.3)]
    plan += [("cascade", "cascade", a.threshold, a.ml_threshold)]
    if Path(a.weights).exists():
        plan += [(f"ml>={t}", "ml", a.threshold, t) for t in (0.5, 0.7, 0.9)]
    results = [asyncio.run(run_mode(m, items, a.weights, mt, th, lbl)) for lbl, m, th, mt in plan]
    summ = [summarize(r) for r in results]
    meta = {"label": LABEL, "command": "python " + " ".join(sys.argv[:1] + sys.argv[1:]) or "", "git_sha": git_sha(),
            "n_test_items": len(items), "assumptions": {"cheap_ok_easy": CHEAP_OK_EASY,
                                                        "cheap_ok_hard": CHEAP_OK_HARD, "strong_ok": STRONG_OK},
            "swept": "complexity thresholds 0.1/0.2/0.3, ml thresholds 0.5/0.7/0.9"}
    Path(a.out + ".json").write_text(json.dumps({"meta": meta, "summary": summ, "raw": results}, indent=1))
    md = [f"# Routing comparison ({LABEL})", "",
          f"git `{meta['git_sha']}` · {len(items)} held-out items · cassette assumptions: cheap right "
          f"{CHEAP_OK_EASY:.0%} on easy / {CHEAP_OK_HARD:.0%} on hard, strong right {STRONG_OK:.0%}. "
          "**These are invented assumptions, not model measurements.** Prices are config placeholders.", "",
          "| mode | pass rate (95% CI) | tier-equivalent cost (USD) | strong share |", "|---|---|---|---|"]
    for r in summ:
        md.append(f"| {r['mode']} | {r['pass_rate']:.1%} ({r['ci95'][0]:.1%}-{r['ci95'][1]:.1%}) | "
                  f"{r['cost_usd']:.6f} | {r['strong_share']:.0%} |")
    Path(a.out + ".md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
