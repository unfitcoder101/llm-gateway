"""Fault-injection experiments. Each one states a hypothesis, injects a fault, and records what happened.

    python -m experiments.run [--only NAME ...] [--out docs/results/experiments]

All faults are SIMULATED (mock providers, in-process gateway, a throwaway local redis-server for the
Redis experiment). Numbers are measured on this machine in this run and saved raw; none are claims
about real providers. Each result has `expected` (written BEFORE running) and an automatic
`verdict` that says whether the measurement matched it. A mismatch is reported, not hidden.
"""
import argparse
import asyncio
import json
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx

from config import Settings
from core.errors import RATE_LIMITED, SERVER_ERROR, ProviderError
from main import create_app
from providers.mock import MockProvider

LABEL = "simulated, mock providers, local machine"
_ids = iter(range(10**9))


def hdr(extra=None):
    return {"x-tenant": "exp", "x-feature": "experiment", "x-request-id": f"exp-{next(_ids)}", **(extra or {})}


def body(text="hello", **kw):
    return {"messages": [{"role": "user", "content": text}], "temperature": 0, **kw}


def settings(**kw) -> Settings:
    base = dict(redis_url="", rate_limit_per_min=10**9, daily_cap=10**9, trace_db=":memory:",
                connect_timeout_s=0.3, read_timeout_s=0.3, backoff_base_s=0.01, mock_latency_s=0.01)
    base.update(kw)
    return Settings(**base)


def client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x", timeout=30)


class Counting(MockProvider):
    """A mock whose behaviour we script: counts upstream calls, can fail or be slow."""

    def __init__(self, name, fail=None, delay=0.0):
        super().__init__(name, latency_s=0)
        self.fail, self.delay, self.calls = fail, delay, 0

    async def chat(self, b):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise ProviderError(self.name, self.fail, 429 if self.fail == RATE_LIMITED else 503)
        return await super().chat(b)


NOTES = {
    "429_storm": "DIAGNOSED: not a gateway bug. The first version of this experiment hypothesised that the breaker stops traffic to a rate-limited provider and compared breaker on vs off; both got exactly 1 call. Reason (core/health.py HealthGate.record): a 429 sets a per-provider cooldown and returns before the breaker is updated, and skip_reason() consults the cooldown first. The original result is kept in git history (commit 38f1399 results). Unit evidence: tests/test_429_cooldown.py (trace shows one rate_limited attempt then skipped_cooldown).",
    "bad_canary": "FINDING: with alpha 0.05 and a check after every request, about a quarter of identical variants were rolled back (peeking). The default prompt_alpha was changed to 0.001 (a Haybittle-Peto style interim boundary) as a result; the second control row shows the effect. Still not a full sequential test.",
    "midstream_break": "The interrupted streams are the ones issued before the breaker learned the primary was broken: failover is impossible after the first chunk, by design (docs/STREAMING.md).",
    "hedging": "Hedging is paid for with extra upstream calls (see upstream_calls); the hedge budget limits it.",
    "redis_killed": "Rate-limit counters, breaker state and idempotency records fall back to per-process memory (see docs/RELIABILITY-GUARANTEES.md for what is lost). With one replica nothing visible changes; with several, limits become per replica.",
}


def pct(values, p):
    s = sorted(values)
    return s[min(len(s) - 1, int(p / 100 * len(s)))] if s else None


# ------------------------------------------------------------------ the experiments

async def exp_redis_killed():
    if not shutil.which("redis-server"):
        return {"skipped": "redis-server not installed"}
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    proc = subprocess.Popen(["redis-server", "--port", str(port), "--save", "", "--appendonly", "no"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), 0.1).close()
                break
            except OSError:
                await asyncio.sleep(0.05)
        app = create_app(settings(redis_url=f"redis://127.0.0.1:{port}", redis_timeout_s=0.1, redis_retry_s=0.5),
                         providers=[Counting("mock-a")])
        phases = {}
        async with client(app) as c:
            async def burst(label, n=30):
                lat, ok = [], 0
                for i in range(n):
                    t = time.perf_counter()
                    r = await c.post("/v1/chat/completions", json=body(f"q{label}{i}"), headers=hdr())
                    lat.append((time.perf_counter() - t) * 1000)
                    ok += r.status_code == 200
                phases[label] = {"requests": n, "ok": ok, "p50_ms": round(pct(lat, 50), 1),
                                 "max_ms": round(max(lat), 1)}
            await burst("redis_up")
            proc.terminate(); proc.wait(5)                                   # the fault: Redis dies  # noqa: E702
            await burst("redis_dead")
            state = (await c.get("/status")).json()["state_backend"]
        return {"phases": phases, "state_backend_after": state,
                "all_ok": all(p["ok"] == p["requests"] for p in phases.values())}
    finally:
        if proc.poll() is None:
            proc.terminate(); proc.wait(5)  # noqa: E702


async def exp_hedging(n=40):
    out = {}
    for label, hedge in (("no_hedging", 0.0), ("hedging_50ms", 0.05)):
        slow, fast = Counting("mock-a", delay=0.4), Counting("mock-b")
        # the slow provider is first in line and "slow" only 1 time in 3 (a tail), like real tail latency
        orig = slow.chat
        k = {"i": 0}

        async def tail(b, orig=orig, k=k, slow=slow):
            k["i"] += 1
            slow.delay = 0.4 if k["i"] % 3 == 0 else 0.0
            return await orig(b)
        slow.chat = tail
        app = create_app(settings(hedge_after_s=hedge, hedge_budget_ratio=1.0, read_timeout_s=2, connect_timeout_s=1,
                                  breaker_min_samples=10**9), providers=[slow, fast])
        lat = []
        async with client(app) as c:
            for i in range(n):
                t = time.perf_counter()
                await c.post("/v1/chat/completions", json=body(f"h{i}"), headers=hdr())
                lat.append((time.perf_counter() - t) * 1000)
        out[label] = {"p50_ms": round(pct(lat, 50), 1), "p95_ms": round(pct(lat, 95), 1), "max_ms": round(max(lat), 1),
                      "upstream_calls": slow.calls + fast.calls, "requests": n}
    return out


class Limited(Counting):
    """Always answers 429 (optionally with a Retry-After)."""

    def __init__(self, name, retry_after=None):
        super().__init__(name)
        self.retry_after = retry_after

    async def chat(self, b):
        self.calls += 1
        raise ProviderError(self.name, RATE_LIMITED, 429, retry_after=self.retry_after)


async def exp_429_storm(n=60):
    """Re-written after diagnosis (docs/EXPERIMENTS.md): the 429 cooldown, not the breaker, parks the provider."""
    out = {}
    for label, retry_after, gap in (("default_cooldown_10s", None, 0.0), ("retry_after_0.25s", 0.25, 0.025)):
        a, b = Limited("mock-a", retry_after), Counting("mock-b")
        app = create_app(settings(retries_per_provider=1), providers=[a, b])
        ok, t0 = 0, time.perf_counter()
        async with client(app) as c:
            for i in range(n):
                r = await c.post("/v1/chat/completions", json=body(f"s{i}"), headers=hdr())
                ok += r.status_code == 200
                if gap:
                    await asyncio.sleep(gap)
            status = (await c.get("/status")).json()
        outcomes: dict[str, int] = {}
        for rec in app.state.recent:
            for att in rec.get("attempts", []):
                if att["provider"] == "mock-a":
                    outcomes[att["outcome"]] = outcomes.get(att["outcome"], 0) + 1
        pa = next(p for p in status["providers"] if p["name"] == "mock-a")
        out[label] = {"requests": n, "ok": ok, "seconds": round(time.perf_counter() - t0, 2),
                      "calls_to_rate_limited_provider": a.calls, "mock_a_attempt_outcomes_in_last_50": outcomes,
                      "breaker_after": pa["breaker"], "breaker_window_size": pa["window_size"]}
    return out


async def exp_all_down():
    a, b = Counting("mock-a", fail=SERVER_ERROR), Counting("mock-b", fail=SERVER_ERROR)
    app = create_app(settings(retries_per_provider=0, breaker_open_s=0.5, breaker_min_samples=3), providers=[a, b])
    res = {}
    async with client(app) as c:
        codes = []
        for i in range(12):
            r = await c.post("/v1/chat/completions", json=body(f"d{i}"), headers=hdr())
            codes.append(r.status_code)
        res["status_codes_while_down"] = sorted(set(codes))
        res["error_type"] = r.json()["error"]["type"]
        a.fail = b.fail = None                                   # the providers come back
        t0 = time.perf_counter()
        recovered_ms = None
        for _ in range(60):
            r = await c.post("/v1/chat/completions", json=body("back"), headers=hdr())
            if r.status_code == 200:
                recovered_ms = round((time.perf_counter() - t0) * 1000)
                break
            await asyncio.sleep(0.05)
        res["recovered_after_ms"] = recovered_ms
        res["breaker_open_s_configured"] = 0.5
    return res


async def exp_midstream_break(n=20):
    from core.chaos import ChaosSwitch
    app = create_app(settings(stream_idle_timeout_s=0.5, stream_ttft_timeout_s=0.5, mock_chunk_delay_s=0.0),
                     providers=[MockProvider("mock-a", latency_s=0, chunk_delay_s=0), MockProvider("mock-b", latency_s=0, chunk_delay_s=0)])
    await ChaosSwitch(app.state.store).set_mode("mock-a", "break")
    interrupted = completed = dup = 0
    async with client(app) as c:
        for i in range(n):
            async with c.stream("POST", "/v1/chat/completions", json=body(f"m{i}", stream=True), headers=hdr()) as r:
                text = "".join([line async for line in r.aiter_lines()])
            interrupted += "stream_interrupted" in text
            completed += "finish_reason\":\"stop" in text
            dup += text.count("[mock] Canned") > 1                       # a second restarted answer in one stream
    return {"streams": n, "interrupted": interrupted, "completed_normally": completed, "streams_with_duplicate_answer": dup}


async def exp_bad_canary():
    from core.demo import run_canary
    out = {}
    for ms in (10, 20, 40):
        r = await run_canary(requests=300, min_samples=ms)
        out[f"min_samples_{ms}"] = {"rolled_back_after_request": r["rolled_back_after_request"],
                                    "candidate_requests_before_rollback": r["rollout"]["variants"].get("v2", {}).get("n")}
    # control: two identical-quality variants must not roll back (false-rollback check)
    import random

    from core.prompts import PromptRegistry
    for alpha in (0.05, 0.001):
        false_rollbacks = 0
        for seed in range(200):
            reg = PromptRegistry(min_samples=20, alpha=alpha)
            reg.register("p", "v1", "a"); reg.register("p", "v2", "b"); reg.start_rollout("p", "v1", "v2", 50)  # noqa: E702
            rnd = random.Random(seed)
            for _ in range(200):
                for v in ("v1", "v2"):
                    reg.record("p", v, rnd.random() < 0.9)
            false_rollbacks += reg.rollouts["p"].status == "rolled_back"
        out[f"false_rollbacks_of_200_identical_variants_alpha_{alpha}"] = false_rollbacks
    return out


async def exp_retry_storm(n=100):
    out = {}
    for label, ratio in (("no_retry_budget", 0.0), ("retry_budget_0.2", 0.2)):
        a = Counting("mock-a", fail=SERVER_ERROR)
        app = create_app(settings(retries_per_provider=3, retry_budget_ratio=ratio, breaker_min_samples=10**9), providers=[a])
        async with client(app) as c:
            for i in range(n):
                await c.post("/v1/chat/completions", json=body(f"r{i}"), headers=hdr())
        out[label] = {"requests": n, "upstream_calls": a.calls, "amplification": round(a.calls / n, 2)}
    return out


async def exp_cache_wrong_hit():
    pairs = [json.loads(line) for line in Path("evals/semantic_pairs.jsonl").read_text().splitlines()]
    near = [p for p in pairs if not p["same"]]
    para = [p for p in pairs if p["same"]]
    out = {}
    for t in (0.7, 0.8, 0.9, 0.95):
        wrong = right = 0
        for group, is_near in ((near, True), (para, False)):
            for p in group:
                app = create_app(settings(cache_enabled=True, cache_semantic=True, cache_semantic_threshold=t),
                                 providers=[Counting("mock-a")])
                async with client(app) as c:
                    await c.post("/v1/chat/completions", json=body(p["a"]), headers=hdr())
                    r = await c.post("/v1/chat/completions", json=body(p["b"]), headers=hdr())
                hit = r.headers["x-cache"].startswith("hit")
                wrong += is_near and hit
                right += (not is_near) and hit
        out[f"threshold_{t}"] = {"wrong_hits": f"{wrong}/{len(near)}", "paraphrase_hits": f"{right}/{len(para)}",
                                 "embedder": "trigram-hash"}
    return out


EXPERIMENTS = {
    "redis_killed": dict(
        fn=exp_redis_killed, title="Redis killed mid-traffic",
        hypothesis="With Redis gone, the gateway keeps answering by falling back to in-memory state.",
        fault="redis-server process terminated between two bursts of 30 requests.",
        expected="All 60 requests succeed; state_backend flips to memory; the dead phase may show one slow request (Redis timeout 0.1 s).",
        verdict=lambda m: "skipped" if "skipped" in m else ("matched" if m["all_ok"] and m["state_backend_after"] != "redis" else "did NOT match")),
    "hedging": dict(
        fn=exp_hedging, title="Slow provider with and without hedging",
        hypothesis="A backup call after 50 ms cuts tail latency when 1 in 3 calls to the primary takes 400 ms.",
        fault="Primary adds 400 ms to every third call; hedge budget generous.",
        expected="p95 drops from ~400 ms to ~60 ms with hedging; upstream calls rise (the cost).",
        verdict=lambda m: "matched" if m["hedging_50ms"]["p95_ms"] < m["no_hedging"]["p95_ms"] * 0.5 and m["hedging_50ms"]["upstream_calls"] > m["no_hedging"]["upstream_calls"] else "did NOT match"),
    "429_storm": dict(
        fn=exp_429_storm, title="429 storm from one provider (re-run after diagnosis)",
        hypothesis="A 429 parks the provider in a per-provider cooldown (Retry-After, else 10 s) after ONE call, so it receives about one call per cooldown window; the breaker takes no part and stays closed; users keep getting answers from the backup.",
        fault="Primary returns 429 on every call: (a) without Retry-After, 60 requests; (b) with Retry-After 0.25 s, 60 requests 25 ms apart.",
        expected="(a) exactly 1 call to the primary, breaker closed, window empty; (b) about elapsed/0.25 calls (roughly 6-8), still no breaker involvement; all 120 requests succeed.",
        verdict=lambda m: "matched" if (m["default_cooldown_10s"]["calls_to_rate_limited_provider"] == 1 and m["default_cooldown_10s"]["breaker_after"] == "closed" and m["default_cooldown_10s"]["breaker_window_size"] == 0 and 3 <= m["retry_after_0.25s"]["calls_to_rate_limited_provider"] <= 12 and m["retry_after_0.25s"]["ok"] == 60 and m["default_cooldown_10s"]["ok"] == 60) else "did NOT match"),
    "all_down": dict(
        fn=exp_all_down, title="All providers down, then back",
        hypothesis="Callers get a clean 503 (not a hang) while down, and service resumes within about one breaker-open window after recovery.",
        fault="Both providers raise 503; later both are repaired. breaker_open_s = 0.5.",
        expected="Only 503s while down; first 200 within ~0.5-1 s of repair.",
        verdict=lambda m: "matched" if m["status_codes_while_down"] == [503] and m["recovered_after_ms"] is not None and m["recovered_after_ms"] < 1500 else "did NOT match"),
    "midstream_break": dict(
        fn=exp_midstream_break, title="Provider breaks in the middle of a stream",
        hypothesis="Once bytes are sent the gateway cannot fail over; it ends the stream with an explicit error event and never replays a second answer.",
        fault="Primary mock breaks after 2 chunks (chaos mode 'break'); streams issued while its breaker is still closed.",
        expected="Some streams are interrupted (the first few); none contain a duplicate answer; after the breaker opens, streams complete via the backup.",
        verdict=lambda m: "matched" if m["streams_with_duplicate_answer"] == 0 and m["interrupted"] > 0 and m["completed_normally"] > 0 else "did NOT match"),
    "bad_canary": dict(
        fn=exp_bad_canary, title="Bad prompt canary, and the false-rollback rate",
        hypothesis="A prompt that always breaks JSON is rolled back soon after both variants reach min_samples; identical variants almost never are.",
        fault="Candidate prompt v2 returns prose when JSON was requested (mock). Control: 200 simulated experiments with equal 90% ok rates.",
        expected="Rollback shortly after ~2 x min_samples requests. Control: with the naive alpha 0.05 and a check after every request, false rollbacks exceed 5% (peeking); with alpha 0.001 (the default after this finding) they are about 0.",
        verdict=lambda m: "matched" if all(m[f"min_samples_{k}"]["rolled_back_after_request"] for k in (10, 20, 40)) and m["false_rollbacks_of_200_identical_variants_alpha_0.001"] <= 2 else "did NOT match"),
    "retry_storm": dict(
        fn=exp_retry_storm, title="Retry storm with and without a retry budget",
        hypothesis="Without a budget, 3 retries multiply load on a failing provider by about 4x; a 20% budget caps amplification near 1.2x.",
        fault="Single provider fails every call; retries_per_provider = 3.",
        expected="amplification ~4.0 without budget, ~1.2-1.5 with.",
        verdict=lambda m: "matched" if m["no_retry_budget"]["amplification"] > 3 and m["retry_budget_0.2"]["amplification"] < 2 else "did NOT match"),
    "cache_wrong_hit": dict(
        fn=exp_cache_wrong_hit, title="Semantic cache wrong hits vs threshold (through the gateway)",
        hypothesis="Raising the threshold lowers wrong hits (and savings) monotonically.",
        fault="30 near-miss and 30 paraphrase pairs sent through a gateway with CACHE_SEMANTIC=true and the trigram embedder.",
        expected="Wrong hits fall as the threshold rises; at 0.7 the majority of near-misses are wrongly served.",
        verdict=lambda m: "matched" if int(m["threshold_0.7"]["wrong_hits"].split("/")[0]) >= 15 and int(m["threshold_0.95"]["wrong_hits"].split("/")[0]) <= int(m["threshold_0.7"]["wrong_hits"].split("/")[0]) else "did NOT match"),
}


def git_sha():
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()


async def run(only):
    results = {}
    for name, e in EXPERIMENTS.items():
        if only and name not in only:
            continue
        t = time.time()
        measured = await e["fn"]()
        results[name] = {"title": e["title"], "hypothesis": e["hypothesis"], "fault": e["fault"], "expected": e["expected"],
                         "measured": measured, "verdict": e["verdict"](measured), "note": NOTES.get(name, ""), "seconds": round(time.time() - t, 1)}
        print(f"{name}: {results[name]['verdict']} ({results[name]['seconds']}s)")
    return results


def to_markdown(results: dict, sha: str) -> str:
    md = [f"# Experiments ({LABEL})", "",
          f"git `{sha}` · command `python -m experiments.run` · raw data: `docs/results/experiments.json`.", "",
          "Each experiment: hypothesis, injected fault, what we expected (written before running), what was measured, and an automatic verdict. All faults are simulated; latencies are from this machine and are not provider measurements.", ""]
    for name, r in results.items():
        md += [f"## {r['title']} (`{name}`)", "", f"- **Hypothesis:** {r['hypothesis']}", f"- **Fault:** {r['fault']}",
               f"- **Expected:** {r['expected']}", f"- **Measured:** `{json.dumps(r['measured'])}`",
               f"- **Verdict:** {r['verdict']}"] + ([f"- **Note:** {r['note']}"] if r["note"] else []) + [""]
    return "\n".join(md)


def main():
    import logging
    logging.disable(logging.WARNING)      # the gateway logs every simulated outage
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--out", default="docs/results/experiments")
    a = ap.parse_args()
    results = asyncio.run(run(a.only))
    sha = git_sha()
    Path(a.out + ".json").write_text(json.dumps({"label": LABEL, "git_sha": sha, "results": results}, indent=1))
    Path(a.out + ".md").write_text(to_markdown(results, sha))


if __name__ == "__main__":
    main()
