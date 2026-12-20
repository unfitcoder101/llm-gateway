"""Multi-replica check: two gateway processes (A and B) share one local redis-server.

    python -m experiments.multi_replica [--out docs/results/multi-replica]

What it shows, with real processes and real sockets (mock providers only, simulated faults):
  1. a chaos switch set through A is seen by B (shared state)
  2. a circuit breaker opened by traffic on A is respected by B, which has never called that provider
  3. the per-IP rate limit is shared: 10 per minute in TOTAL across A and B
  4. after Redis is killed, each replica falls back to its own memory: the breaker and the chaos
     switch are lost, and the rate limit becomes per replica (the effective limit rises).
Processes started here are stopped here, by PID.
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

LABEL = "simulated, mock providers, two local uvicorn processes + one local redis-server"
H = {"x-tenant": "multi", "x-feature": "replica-check"}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port, tries=100):
    for _ in range(tries):
        try:
            socket.create_connection(("127.0.0.1", port), 0.1).close()
            return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError(f"nothing listening on {port}")


def chat(c: httpx.Client, base: str, n: int):
    return c.post(f"{base}/v1/chat/completions", headers={**H, "x-request-id": f"mr-{n}"},
                  json={"messages": [{"role": "user", "content": f"hello {n}"}], "temperature": 1.0})


def breaker_state(c, base, provider="mock-a"):
    p = next(p for p in c.get(f"{base}/status").json()["providers"] if p["name"] == provider)
    return {"breaker": p["breaker"], "chaos": p["chaos"]}


def run() -> dict:
    rport, aport, bport = free_port(), free_port(), free_port()
    procs: list[subprocess.Popen] = []
    out: dict = {}
    env = {**os.environ, "REDIS_URL": f"redis://127.0.0.1:{rport}", "PROVIDER_ORDER": "mock-a,mock-b",
           "MOCK_LATENCY_S": "0", "RATE_LIMIT_PER_MIN": "10", "DAILY_CAP": "100000", "TRACE_DB": ":memory:",
           "REDIS_TIMEOUT_S": "0.2", "REDIS_RETRY_S": "30", "BREAKER_OPEN_S": "60", "DEMO_USE_REAL_PROVIDERS": "false",
           "GATEWAY_API_KEY": ""}
    try:
        redis = subprocess.Popen(["redis-server", "--port", str(rport), "--save", "", "--appendonly", "no"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(redis)
        wait_port(rport)
        for port in (aport, bport):
            procs.append(subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "main:create_app", "--factory", "--port", str(port), "--log-level", "error"],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        wait_port(aport)
        wait_port(bport)
        a, b = f"http://127.0.0.1:{aport}", f"http://127.0.0.1:{bport}"
        with httpx.Client(timeout=10) as c:
            out["initial"] = {"A": breaker_state(c, a), "B": breaker_state(c, b)}
            # 1. chaos set on A, read on B
            c.post(f"{a}/chaos/mock-a?mode=fail")
            out["chaos_set_on_A_seen_by_B"] = breaker_state(c, b)["chaos"]
            # 2. traffic on A only opens the breaker for mock-a
            codes_a = [chat(c, a, i).status_code for i in range(4)]
            out["after_traffic_on_A_only"] = {"statuses_from_A": codes_a, "A": breaker_state(c, a), "B": breaker_state(c, b)}
            rb = chat(c, b, 100)
            served = rb.headers.get("x-served-by")
            req = c.get(f"{b}/status").json()["requests"][0]
            out["B_first_request"] = {"status": rb.status_code, "served_by": served,
                                      "attempts": [x["outcome"] for x in req["attempts"]]}
            # 3. shared rate limit: 10/min in total; 5 requests were already sent (4 on A, 1 on B)
            ok = 5
            for i in range(200, 215):
                r = chat(c, a if i % 2 else b, i)
                ok += r.status_code == 200
            out["shared_rate_limit"] = {"limit_per_min": 10, "accepted_in_total_across_A_and_B": ok}
            # 4. kill Redis
            redis.terminate()
            redis.wait(5)
            time.sleep(0.5)
            chat(c, a, 300)
            chat(c, b, 301)                          # let each replica notice (first call after the outage)
            time.sleep(0.3)
            after = {"A": breaker_state(c, a), "B": breaker_state(c, b),
                     "state_backend_A": c.get(f"{a}/status").json()["state_backend"],
                     "state_backend_B": c.get(f"{b}/status").json()["state_backend"]}
            ok_a = sum(chat(c, a, 400 + i).status_code == 200 for i in range(15))
            ok_b = sum(chat(c, b, 500 + i).status_code == 200 for i in range(15))
            after["rate_limit_after_redis_death"] = {"limit_per_min": 10, "accepted_by_A": ok_a, "accepted_by_B": ok_b,
                                                     "note": "each replica counts on its own now; the single request each sent while noticing the outage is not included"}
            out["after_redis_killed"] = after
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
    return out


def verdicts(m: dict) -> dict:
    return {
        "chaos_is_shared": m["chaos_set_on_A_seen_by_B"] == "fail",
        "breaker_opened_on_A_is_respected_by_B": m["after_traffic_on_A_only"]["B"]["breaker"] == "open"
                                                  and "skipped_breaker_open" in m["B_first_request"]["attempts"],
        "rate_limit_is_shared": m["shared_rate_limit"]["accepted_in_total_across_A_and_B"] == 10,
        "breaker_state_lost_without_redis": m["after_redis_killed"]["B"]["breaker"] != "open",
        "rate_limit_becomes_per_replica": m["after_redis_killed"]["rate_limit_after_redis_death"]["accepted_by_A"]
                                           + m["after_redis_killed"]["rate_limit_after_redis_death"]["accepted_by_B"] > 10,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/results/multi-replica")
    a = ap.parse_args()
    m = run()
    v = verdicts(m)
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    Path(a.out + ".json").write_text(json.dumps({"label": LABEL, "git_sha": sha, "command": "python -m experiments.multi_replica",
                                                  "measured": m, "checks": v}, indent=1))
    md = [f"# Multi-replica check ({LABEL})", "", f"git `{sha}` · command `python -m experiments.multi_replica`", "",
          "| check | result |", "|---|---|"] + [f"| {k} | {'yes' if x else '**NO**'} |" for k, x in v.items()]
    md += ["", "Raw measurements:", "```json", json.dumps(m, indent=1), "```"]
    Path(a.out + ".md").write_text("\n".join(md) + "\n")
    print("\n".join(md[:12]))


if __name__ == "__main__":
    main()
