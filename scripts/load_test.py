"""Small load test against the MOCK providers. Every number it prints is measured
in this run; nothing is hard-coded. Results are SIMULATED (mock providers, local machine).

Start a gateway with mocks only and limits high enough, e.g.:
  PROVIDER_ORDER=mock-a,mock-b RATE_LIMIT_PER_MIN=100000 DAILY_CAP=100000 \
    .venv/bin/uvicorn main:create_app --factory --port 8000
Then:
  .venv/bin/python scripts/load_test.py -n 200 -c 10            # print only
  .venv/bin/python scripts/load_test.py -n 200 -c 10 --save     # also write docs/results/load-test-mock.txt

Phases:
  1. healthy      N requests, both mocks ok
  2. failover     mock-a set to "fail", ONE request timed on its own = measured failover time
  3. broken       N requests while mock-a is still failing
  4. cleanup      mock-a set back to "ok"
Requests are sent with public headers (no key), so the gateway only routes them to mocks.
"""
import argparse
import asyncio
import math
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx

LABEL = "simulated, mock providers, local machine"
BODY = {"messages": [{"role": "user", "content": "load test"}]}


def percentile(values, p):
    """Nearest-rank percentile: the smallest value with at least p% of data at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def summarize(results):
    """results: list of (http_status, served_by or None, latency_ms)."""
    lat = [r[2] for r in results]
    errors = sum(1 for status, _, _ in results if not 200 <= status < 300)
    served = {}
    for _, who, _ in results:
        served[who or "none"] = served.get(who or "none", 0) + 1
    n = len(results)
    return {"n": n, "errors": errors, "error_rate": errors / n if n else 0.0,
            "p50_ms": percentile(lat, 50), "p95_ms": percentile(lat, 95), "served_by": served}


def _headers(tag):
    return {"x-tenant": "load-test", "x-feature": "load-test",
            "x-request-id": f"lt-{tag}-{uuid.uuid4().hex[:8]}"}


async def one_request(client, tag):
    start = time.perf_counter()
    try:
        r = await client.post("/v1/chat/completions", json=BODY, headers=_headers(tag))
        return r.status_code, r.headers.get("x-served-by"), (time.perf_counter() - start) * 1000
    except httpx.HTTPError:
        return 0, None, (time.perf_counter() - start) * 1000


async def burst(client, n, concurrency, tag):
    sem = asyncio.Semaphore(concurrency)

    async def guarded():
        async with sem:
            return await one_request(client, tag)

    return await asyncio.gather(*(guarded() for _ in range(n)))


async def chaos(client, provider, mode):
    r = await client.post(f"/chaos/{provider}", params={"mode": mode})
    if r.status_code != 200:
        raise SystemExit(f"could not set chaos on {provider}: {r.status_code} {r.text}")


async def preflight(client, n):
    st = (await client.get("/status")).json()
    names = {p["name"]: p for p in st["providers"]}
    if "mock-a" not in names or "mock-b" not in names:
        raise SystemExit("needs mock-a and mock-b configured (PROVIDER_ORDER=mock-a,mock-b)")
    needed = 2 * n + 5
    u = st.get("usage", {})
    if u.get("rate_limit_per_min", 0) < needed:
        raise SystemExit(f"rate limit is {u.get('rate_limit_per_min')}/min but this run needs "
                         f"~{needed}; restart the gateway with RATE_LIMIT_PER_MIN=100000")
    if u.get("daily_cap", 0) - u.get("requests_today", 0) < needed:
        raise SystemExit(f"daily cap too low for ~{needed} requests; restart with DAILY_CAP=100000")
    # A breaker left open by an earlier run would skew the healthy phase: wait it out.
    wait = names["mock-a"].get("cooldown_left_s", 0)
    if names["mock-a"]["breaker"] == "open" and wait:
        print(f"mock-a breaker still open from an earlier run; waiting {wait:.0f}s", file=sys.stderr)
        await asyncio.sleep(wait + 0.5)


async def run(client, n=200, concurrency=10):
    await preflight(client, n)
    await chaos(client, "mock-a", "ok")
    await chaos(client, "mock-b", "ok")
    try:
        healthy = summarize(await burst(client, n, concurrency, "healthy"))

        await chaos(client, "mock-a", "fail")
        status, served, ms = await one_request(client, "failover")
        latest = (await client.get("/status")).json()["requests"][0]
        failover = {"status": status, "served_by": served, "latency_ms": ms,
                    "failovers": latest.get("failovers", 0)}

        broken = summarize(await burst(client, n, concurrency, "broken"))
    finally:
        await chaos(client, "mock-a", "ok")

    report = {"healthy": healthy, "failover": failover, "broken": broken}
    report["text"] = render(report, n, concurrency)
    return report


def _fmt(s):
    return (f"  requests {s['n']:>5}   errors {s['errors']:>4} ({s['error_rate']:.1%})   "
            f"p50 {s['p50_ms']:.1f} ms   p95 {s['p95_ms']:.1f} ms\n"
            f"  served by {s['served_by']}")


def render(report, n, concurrency):
    fo = report["failover"]
    lines = [
        f"LOAD TEST ({LABEL})",
        f"run at {datetime.now(UTC):%Y-%m-%d %H:%M:%S} UTC · {n} requests per phase · "
        f"concurrency {concurrency}",
        "",
        "phase 1 - both mocks ok",
        _fmt(report["healthy"]),
        "",
        "phase 2 - mock-a set to fail, one request timed alone (failover time, simulated)",
        f"  status {fo['status']}   served by {fo['served_by']}   failovers {fo['failovers']}   "
        f"latency {fo['latency_ms']:.1f} ms",
        "",
        "phase 3 - mock-a still failing (breaker opens, later requests skip it)",
        _fmt(report["broken"]),
        "",
        "Latency is measured by this script on the client side and includes the gateway's",
        "retry backoff. Mock latency is a config value (MOCK_LATENCY_S), not a real provider.",
    ]
    return "\n".join(lines)


def _git_sha() -> str:
    """'<short sha>[+dirty]' like the other saved results (no import of the repo packages: this script runs from scripts/)."""
    root = Path(__file__).resolve().parent.parent
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=root, capture_output=True, text=True, check=True).stdout.strip()
        return sha + ("+dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def write_report(text: str, args, out: Path | None = None) -> Path:
    out = out or Path(__file__).resolve().parent.parent / "docs" / "results" / "load-test-mock.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    head = (f"# Load test, simulated, mock providers, local machine (one uvicorn process, Python {sys.version.split()[0]}).\n"
            f"# git {_git_sha()}  {datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}\n"
            f"# command: python scripts/load_test.py -n {args.n} -c {args.concurrency} --url {args.url} --save\n"
            "# Latency here is mostly the mock's configured delay (MOCK_LATENCY_S) plus local HTTP overhead: it says\n"
            "# nothing about real providers.\n\n")
    out.write_text(head + text + "\n")
    return out


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("-n", type=int, default=200, help="requests per phase")
    ap.add_argument("-c", "--concurrency", type=int, default=10)
    ap.add_argument("--save", action="store_true", help="write docs/results/load-test-mock.txt")
    args = ap.parse_args()
    async with httpx.AsyncClient(base_url=args.url, timeout=60) as client:
        try:
            report = await run(client, args.n, args.concurrency)
        except httpx.ConnectError:
            raise SystemExit(f"gateway not reachable at {args.url}") from None
    print(report["text"])
    if args.save:
        out = write_report(report["text"], args)
        print(f"\nsaved to {out}")


if __name__ == "__main__":
    asyncio.run(main())
