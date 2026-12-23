"""Opt-in local Groq-only pilot. Plan first; never calls a model without --run and confirmation."""
import argparse
import asyncio
import hashlib
import json
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx

from config import Settings
from evals.data import CATEGORIES, load_items, unreviewed_count
from evals.run import make_report, run_eval, to_markdown

MODEL = "openai/gpt-oss-20b"
# Published paid rates, checked 2026-12-24 at https://console.groq.com/docs/models.
# A reference estimate only; actual charges/quotas are determined by your account.
INPUT_USD_PER_M = 0.17
OUTPUT_USD_PER_M = 0.36


def select_items(per_category: int) -> list[dict]:
    """Deterministic, balanced prefix sample; never include rejected labels."""
    items = []
    for category in CATEGORIES:
        subset = load_items((category,))[:per_category]
        if len(subset) != per_category:
            raise ValueError(f"not enough active items in {category}")
        items.extend(subset)
    return items


def local_settings(api_key: str, trace_db: str, daily_cap: int) -> Settings:
    # Use fresh settings rather than inheriting possibly expensive service config.
    return Settings(groq_api_key=api_key, groq_model=MODEL, provider_order=["groq"],
                    gateway_api_key=secrets.token_urlsafe(32), demo_use_real_providers=True,
                    redis_url="", retries_per_provider=0, hedge_after_s=0,
                    routing_mode="off", cache_enabled=False, rate_limit_per_min=10,
                    daily_cap=daily_cap, max_input_chars=10000, max_output_tokens=256,
                    trace_db=trace_db, trace_full_prompts=False)


async def evaluate(items: list[dict], rpm: int, api_key: str, out: Path, command: str) -> dict:
    from main import create_app

    out.mkdir(parents=True, exist_ok=False)
    dataset = json.dumps(items, ensure_ascii=False, indent=2) + "\n"
    (out / "items.json").write_text(dataset, encoding="utf-8")
    settings = local_settings(api_key, str(out / "traces.db"), len(items))
    app = create_app(settings)
    captured: dict[str, dict] = {}

    async def capture(response: httpx.Response) -> None:
        # Save only public response fields, never request headers or API credentials.
        await response.aread()
        item_id = response.request.headers["x-request-id"].split("-", 2)[-1]
        body = response.json()
        if response.status_code == 200:
            choice = body["choices"][0]
            usage = body.get("usage") or {}
            captured[item_id] = {"model_returned": body.get("model"),
                                 "finish_reason": choice.get("finish_reason"),
                                 "response": choice["message"].get("content") or "",
                                 "prompt_tokens": usage.get("prompt_tokens"),
                                 "completion_tokens": usage.get("completion_tokens")}
        else:
            captured[item_id] = {"error_type": body.get("error", {}).get("type")}

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://local-gateway",
                                     event_hooks={"response": [capture]}) as client:
            results = await run_eval(client, items, concurrency=1, max_rpm=rpm,
                                     headers={"authorization": f"Bearer {settings.gateway_api_key}"})
    report = make_report(out.name, results, "baseline", items, command,
                         "real Groq, local ASGI gateway, exploratory prefix sample")
    known_costs = []
    incomplete = 0
    for row in results:
        row.update(captured.get(row["id"], {}))
        tin, tout = row.get("prompt_tokens"), row.get("completion_tokens")
        if (row.get("model_returned") == MODEL and isinstance(tin, int)
                and isinstance(tout, int) and row["status"] == 200):
            cost = (tin * INPUT_USD_PER_M + tout * OUTPUT_USD_PER_M) / 1_000_000
            row["cost_usd"] = round(cost, 8)
            known_costs.append(cost)
        else:
            row["cost_usd"] = None
            incomplete += 1
    report["meta"].update({"provider": "groq", "requested_model": MODEL,
                           "dataset_sha256": hashlib.sha256(dataset.encode()).hexdigest(),
                           "rpm": rpm, "concurrency": 1, "retries_per_provider": 0,
                           "max_output_tokens": 256, "stream": False,
                           "price_source": "https://console.groq.com/docs/models",
                           "price_checked": "2026-12-24"})
    report["summary"]["cost_usd_total"] = round(sum(known_costs), 8) if not incomplete else None
    report["summary"]["paid_rate_estimate_known_responses_usd"] = round(sum(known_costs), 8)
    report["summary"]["cost_unknown_responses"] = incomplete
    report["summary"]["reviewed_only_passes"] = sum(
        r["passed"] for r in results if r["label_status"] == "reviewed")
    report["summary"]["reviewed_only_items"] = sum(r["label_status"] == "reviewed" for r in results)
    md = to_markdown(report)
    md += (f"\nModel requested: {MODEL}. Local ASGI latency; TTFT not measured.\n"
           f"Paid-rate reference estimate for {len(known_costs)} known responses: "
           f"${sum(known_costs):.8f}; unknown usage or model: {incomplete}. "
           "This is not the billed amount.\n"
           f"Reviewed-only passes: {report['summary']['reviewed_only_passes']}/"
           f"{report['summary']['reviewed_only_items']}. Draft scores are exploratory.\n"
           "Balanced prefix sample (not random); no inference about general model quality.\n")
    (out / "baseline.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (out / "baseline.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"Saved local artifacts: {out}")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-category", type=int, choices=range(1, 6), default=5)
    parser.add_argument("--rpm", type=int, choices=range(1, 6), default=5)
    parser.add_argument("--run", action="store_true", help="explicit opt-in to real Groq calls")
    args = parser.parse_args()
    items = select_items(args.per_category)
    count = len(items)
    print(f"Model: {MODEL}; {count} gateway requests, max {count} provider attempts;"
          f" {args.rpm}/min, no retries, no Gemini, no mocks.")
    print(f"Reviewed: {count - unreviewed_count(items)}/{count}; others are draft labels.")
    for item in items:
        print(f"  {item['id']} ({item['label_status']})")
    if not args.run:
        print("Plan only. No API calls made.")
        return 0
    api_key = Settings.from_env().groq_api_key
    if not api_key:
        print("Groq API key is missing. Aborted without calls.")
        return 1
    print("Proceed only if this key belongs to your Free Plan project and remaining quota is sufficient.")
    if input(f"Type {count} to confirm real Groq calls: ").strip() != str(count):
        print("Cancelled. No calls made.")
        return 1
    out = Path("evals/out") / ("groq-" + datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f"))
    report = asyncio.run(evaluate(items, args.rpm, api_key, out,
                                  "python -m evals.groq_baseline " + " ".join(sys.argv[1:])))
    return int(report["summary"]["non_200"] > 0)


if __name__ == "__main__":
    sys.exit(main())
