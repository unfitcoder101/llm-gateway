"""Eval runner: send golden items through the gateway over HTTP and score the replies.

    python -m evals.run --url http://localhost:8000 --variant baseline --out docs/results/my-run

Every call goes through the real gateway (x-feature: eval), so routing, failover, cost
and tracing are exercised, not bypassed. Results (raw per-item JSON + a markdown summary)
are saved; numbers are only ever taken from such saved runs.
Pass rates come with bootstrap 95% intervals. Draft (unreviewed) labels are counted in
every report. CI runs this against the SYNTHETIC replay cassette: it checks the harness,
NOT model quality.
"""
import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

from evals.data import CATEGORIES, VARIANTS, apply_variant, load_items, unreviewed_count
from evals.scorers import score
from evals.stats import bootstrap_ci, mean

LABEL = "simulated, mock providers, local machine"


def git_sha() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, check=True).stdout.strip()
        return sha + ("+dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


class Pacer:
    """Start at most `rpm` requests per minute (client-side politeness, 0 = unlimited)."""

    def __init__(self, rpm: float):
        self.interval = 60.0 / rpm if rpm else 0.0
        self._next = 0.0
        self._lock = asyncio.Lock()

    async def wait(self):
        if not self.interval:
            return
        async with self._lock:
            now = time.monotonic()
            delay = max(0.0, self._next - now)
            self._next = max(now, self._next) + self.interval
        if delay:
            await asyncio.sleep(delay)


async def _one(client, item, variant, run_id, step, headers, pacer, sem, stream) -> dict:
    messages = apply_variant(item["messages"], variant)
    req_id = f"{run_id}-{item['id']}"
    h = {"x-tenant": "eval", "x-feature": "eval", "x-request-id": req_id, "x-run-id": run_id,
         "x-step": str(step), **headers}
    body = {"messages": messages, "temperature": 0, "max_tokens": 256}
    async with sem:
        await pacer.wait()
        start = time.perf_counter()
        ttft = None
        text, status, resp_headers = "", 0, {}
        try:
            if stream:
                text, status, resp_headers, ttft = await _stream_call(client, body, h, start)
            else:
                r = await client.post("/v1/chat/completions", json=body, headers=h)
                status, resp_headers = r.status_code, r.headers
                if status == 200:
                    text = r.json()["choices"][0]["message"]["content"] or ""
        except httpx.HTTPError as e:
            status, text = 0, f"[transport error: {type(e).__name__}]"
        latency = (time.perf_counter() - start) * 1000
    res = score(item, text) if status == 200 else {"passed": False, "score": 0.0,
                                                   "detail": f"http {status}"}
    return {"id": item["id"], "category": item["category"], "label_status": item["label_status"],
            "passed": res["passed"], "score": res["score"], "detail": res["detail"],
            "status": status, "latency_ms": round(latency, 1),
            "ttft_ms": None if ttft is None else round(ttft, 1),
            "served_by": resp_headers.get("x-served-by"), "cache": resp_headers.get("x-cache"),
            "cost_usd": float(resp_headers.get("x-cost-estimate-usd") or 0.0),
            "response": text[:160]}


async def _stream_call(client, body, headers, start):
    """Streaming call: time-to-first-token is when the first content delta arrives."""
    text, ttft, resp_headers, status = [], None, {}, 0
    async with client.stream("POST", "/v1/chat/completions", json={**body, "stream": True},
                             headers=headers) as r:
        status, resp_headers = r.status_code, r.headers
        if status != 200:
            await r.aread()
            return "", status, resp_headers, None
        async for line in r.aiter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            delta = json.loads(line[6:])["choices"][0]["delta"].get("content")
            if delta:
                if ttft is None:
                    ttft = (time.perf_counter() - start) * 1000
                text.append(delta)
    return "".join(text), status, resp_headers, ttft


async def run_eval(client, items, variant="baseline", concurrency=4, max_rpm=0, headers=None,
                   stream=False) -> list[dict]:
    run_id = f"eval-{uuid.uuid4().hex[:8]}"
    sem, pacer = asyncio.Semaphore(concurrency), Pacer(max_rpm)
    tasks = [_one(client, it, variant, run_id, i, headers or {}, pacer, sem, stream)
             for i, it in enumerate(items)]
    return await asyncio.gather(*tasks)


def percentile(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))]


def summarize(results: list[dict]) -> dict:
    def block(rs):
        vals = [1.0 if r["passed"] else 0.0 for r in rs]
        lo, hi = bootstrap_ci(vals)
        return {"n": len(rs), "pass_rate": round(mean(vals), 4), "ci95": [round(lo, 4), round(hi, 4)]}
    lat = [r["latency_ms"] for r in results]
    ttft = [r["ttft_ms"] for r in results if r["ttft_ms"] is not None]
    served: dict[str, int] = {}
    for r in results:
        served[r["served_by"] or "none"] = served.get(r["served_by"] or "none", 0) + 1
    return {"overall": block(results),
            "per_category": {c: block([r for r in results if r["category"] == c])
                             for c in CATEGORIES if any(r["category"] == c for r in results)},
            "latency_ms": {"p50": percentile(lat, 0.5), "p95": percentile(lat, 0.95)},
            "ttft_ms": {"p50": percentile(ttft, 0.5), "p95": percentile(ttft, 0.95)} if ttft else None,
            "cache_hit_rate": round(sum(1 for r in results if r["cache"] == "hit") / len(results), 4),
            "cost_usd_total": round(sum(r["cost_usd"] for r in results), 6),
            "served_by": served,
            "non_200": sum(1 for r in results if r["status"] != 200)}


def to_markdown(report: dict) -> str:
    m, s = report["meta"], report["summary"]
    lines = [f"# Eval report: {m['name']}", "",
             f"- label: **{m['label']}**", f"- command: `{m['command']}`",
             f"- date: {m['date']}  git: {m['git_sha']}  variant: {m['variant']}",
             f"- **human-reviewed labels: {m['items'] - m['unreviewed']} of {m['items']} "
             f"({(m['items'] - m['unreviewed']) / m['items']:.0%}); the other {m['unreviewed']} are drafts**"
             if m["items"] else "- no items", "",
             "| category | n | pass rate | 95% CI |", "|---|---|---|---|"]
    for name, b in {"OVERALL": s["overall"], **s["per_category"]}.items():
        lines.append(f"| {name} | {b['n']} | {b['pass_rate']:.1%} | {b['ci95'][0]:.1%} to {b['ci95'][1]:.1%} |")
    lat = s["latency_ms"]
    lines += ["", f"latency p50/p95 ms: {lat['p50']} / {lat['p95']}",
              f"estimated cost USD (config prices, verify before quoting): {s['cost_usd_total']}",
              f"cache hit rate: {s['cache_hit_rate']:.1%}   served_by: {s['served_by']}   non-200: {s['non_200']}",
              "", "CI runs use a synthetic replay cassette: this checks the harness, not model quality."
              if "replay" in m["label"] else ""]
    return "\n".join(lines) + "\n"


def make_report(name, results, variant, items, command, label=LABEL) -> dict:
    return {"meta": {"name": name, "label": label, "command": command,
                     "date": time.strftime("%Y-%m-%d %H:%M:%S"), "git_sha": git_sha(),
                     "variant": variant, "items": len(items), "unreviewed": unreviewed_count(items)},
            "summary": summarize(results), "results": results}


async def main_async(a) -> int:
    items = load_items(a.categories)[: a.limit or None]
    headers = {}
    if a.api_key_env:
        headers["authorization"] = f"Bearer {os.environ[a.api_key_env]}"  # read from env only
    async with httpx.AsyncClient(base_url=a.url, timeout=60) as client:
        results = await run_eval(client, items, a.variant, a.concurrency, a.max_rpm, headers, a.stream)
    judge = None
    if a.judge_url:
        from evals.judge import judge_report, load_calibration
        async with httpx.AsyncClient(base_url=a.judge_url, timeout=60) as jc:
            judge = await judge_report(jc, items, results, load_calibration(), headers)
    report = make_report(Path(a.out).name, results, a.variant, items, "python -m evals.run " + " ".join(sys.argv[1:]),
                         a.label)
    if judge:
        report["judge"] = judge
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out + ".json").write_text(json.dumps(report, indent=1))
    Path(a.out + ".md").write_text(to_markdown(report))
    print(to_markdown(report))
    return 0


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Run golden evals through the gateway")
    p.add_argument("--url", default="http://localhost:8000")
    p.add_argument("--categories", nargs="+", default=list(CATEGORIES), choices=CATEGORIES)
    p.add_argument("--variant", default="baseline", choices=list(VARIANTS))
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--max-rpm", type=float, default=0, help="client-side cap, 0 = none")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--stream", action="store_true", help="use SSE streaming to measure time-to-first-token")
    p.add_argument("--api-key-env", default="", help="NAME of an env var holding the gateway key")
    p.add_argument("--judge-url", default="", help="a SECOND gateway whose provider differs from the tested one")
    p.add_argument("--label", default=LABEL)
    p.add_argument("--out", required=True, help="path prefix for .json and .md")
    return p.parse_args(argv)


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async(parse_args())))
