"""Plan (never execute) a real-provider baseline: how many requests and roughly what they cost.

    python -m evals.real_plan --limit 20 --rpm 10 [--check-keys]

Prints an ESTIMATE from token counts (chars/4) and the PLACEHOLDER prices in core/catalog.py (verify them
against the providers' pricing pages). It makes no network call. With --check-keys it reports only whether a
key is SET (through the app's own settings loader), never the key.
"""
import argparse
import math

from core.catalog import CATALOG
from core.cost import estimate_tokens
from core.redact import prompt_text
from evals.data import load_items

ASSUMED_OUTPUT_TOKENS = 80          # typical short answer for these tasks (an assumption, not a measurement)
OUTPUT_CAP = 256                    # the gateway's MAX_OUTPUT_TOKENS default


def plan(limit: int, rpm: int, categories=None, repeats: int = 1) -> dict:
    items = load_items(tuple(categories) if categories else load_items.__defaults__[0])  # type: ignore[index]
    items = items[:limit] if limit else items
    tokens_in = sum(estimate_tokens(prompt_text(it["messages"])) for it in items) * repeats
    n = len(items) * repeats
    per_provider = {}
    for m in CATALOG:
        expected = (tokens_in * m.in_per_m + n * ASSUMED_OUTPUT_TOKENS * m.out_per_m) / 1e6
        worst = (tokens_in * m.in_per_m + n * OUTPUT_CAP * m.out_per_m) / 1e6
        per_provider[m.provider] = {"model": m.model, "expected_usd": expected, "worst_usd": worst,
                                    "in_per_m": m.in_per_m, "out_per_m": m.out_per_m}
    return {"requests": n, "requests_worst_case": 2 * n,         # every request failing over to the second provider
            "tokens_in_estimate": tokens_in, "assumed_output_tokens": ASSUMED_OUTPUT_TOKENS,
            "rpm": rpm, "minutes_at_rpm": math.ceil(n / rpm) if rpm else 0, "per_provider": per_provider}


def render(p: dict) -> str:
    lines = [f"Planned real requests : {p['requests']} (up to {p['requests_worst_case']} if every one fails over)",
             f"Throttle              : {p['rpm']} requests/min  ->  about {p['minutes_at_rpm']} min",
             f"Input tokens (est.)   : {p['tokens_in_estimate']}   (chars/4; output assumed {p['assumed_output_tokens']} tokens each, cap {OUTPUT_CAP})",
             "Estimated cost if ALL requests went to that provider (placeholder prices, verify before quoting):"]
    for name, v in p["per_provider"].items():
        lines.append(f"  {name:8s} {v['model']:24s} expected ${v['expected_usd']:.4f}   worst ${v['worst_usd']:.4f}"
                     f"   (${v['in_per_m']}/M in, ${v['out_per_m']}/M out)")
    lines.append("Free tiers usually cost $0 but have request/day and tokens/min limits that change: check your own dashboards.")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20, help="0 = all items")
    ap.add_argument("--rpm", type=int, default=10)
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--check-keys", action="store_true")
    a = ap.parse_args()
    print(render(plan(a.limit, a.rpm, repeats=a.repeats)))
    if a.check_keys:
        from config import Settings
        s = Settings.from_env()
        print(f"keys set: groq={'yes' if s.groq_api_key else 'NO'}  gemini={'yes' if s.gemini_api_key else 'NO'}")


if __name__ == "__main__":
    main()
