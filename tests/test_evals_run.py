"""End-to-end harness test: runner -> gateway (replay mock) -> scorers -> report -> gate.

This proves the harness works. It says NOTHING about model quality (the cassette is synthetic).
"""
import json
from pathlib import Path

import httpx
import pytest

from evals.data import CATEGORIES, load_items
from evals.gate import compare
from evals.run import make_report, run_eval, to_markdown
from main import create_app

CASSETTE = "evals/cassettes/synthetic.jsonl"


@pytest.fixture
def client(settings):
    settings.provider_order = ["mock-replay"]
    settings.replay_cassette = CASSETTE
    settings.max_input_chars = 10_000
    app = create_app(settings)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw")


async def report_for(client, variant, items=None):
    items = items or load_items()
    results = await run_eval(client, items, variant, concurrency=8)
    return make_report(f"t-{variant}", results, variant, items, "test")


async def test_baseline_run_hits_every_item_through_the_gateway(client):
    rep = await report_for(client, "baseline")
    assert rep["summary"]["non_200"] == 0               # no cassette misses
    assert rep["summary"]["served_by"] == {"mock-replay": 161}
    assert rep["meta"]["unreviewed"] == 161             # all labels are drafts
    assert set(rep["summary"]["per_category"]) == set(CATEGORIES)
    overall = rep["summary"]["overall"]
    assert overall["n"] == 161 and overall["ci95"][0] < overall["pass_rate"] < overall["ci95"][1] + 1e-9
    md = to_markdown(rep)
    assert "unreviewed (draft) labels: 161 of 161" in md and "simulated, mock providers" in md


async def test_run_is_traced_as_one_run(client):
    rep = await report_for(client, "baseline", load_items(["classification"])[:5])
    runs = client._transport.app.state.traces.list_runs()
    assert runs[0]["steps"] == 5 and rep["summary"]["non_200"] == 0


async def test_gate_passes_identical_runs_and_fails_the_seeded_worse_prompt(client):
    base = await report_for(client, "baseline")
    worse = await report_for(client, "worse")
    assert not compare(base, base)["failed"]
    res = compare(base, worse)
    assert res["failed"] and res["scopes"]["overall"]["regression"]
    assert res["scopes"]["overall"]["ci95"][1] < 0       # interval excludes zero


async def test_gate_ignores_small_samples_and_small_drops(client):
    base = await report_for(client, "baseline")
    worse = await report_for(client, "worse")
    tiny_b = {**base, "results": base["results"][:10]}
    tiny_w = {**worse, "results": worse["results"][:10]}
    assert not compare(tiny_b, tiny_w, min_n=30)["failed"]          # sample too small
    assert not compare(base, worse, max_drop=0.9)["failed"]         # drop smaller than threshold


def test_cassette_holds_hashes_not_prompts():
    text = Path(CASSETTE).read_text()
    for it in load_items():
        assert it["messages"][-1]["content"] not in text
    assert all(set(json.loads(line)) == {"key", "content", "tags"} for line in text.splitlines())


async def test_replay_miss_fails_loudly(client):
    r = await client.post("/v1/chat/completions", headers={"x-tenant": "t", "x-feature": "f",
                          "x-request-id": "x1"}, json={"messages": [{"role": "user", "content": "unrecorded"}]})
    assert r.status_code == 502 and "rejected the request" in r.json()["error"]["message"]


async def test_judge_must_differ_from_tested_provider(settings):
    from evals.judge import SameProviderError, judge_one, judge_report, load_calibration
    from tests.conftest import FakeProvider

    class Judge(FakeProvider):
        async def chat(self, body):
            return {"choices": [{"message": {"content": "GOOD"}}]}

    app = create_app(settings, providers=[Judge("mock-judge")])
    jc = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://j")
    assert await judge_one(jc, "q", "a", "mock-replay", "j1") is True
    with pytest.raises(SameProviderError):
        await judge_one(jc, "q", "a", "mock-judge", "j2")
    items = load_items(["factual_qa"])[:3]
    results = [{"id": it["id"], "status": 200, "response": "x", "served_by": "mock-replay"} for it in items]
    rep = await judge_report(jc, items, results, load_calibration())
    assert rep["judged"] == 3 and rep["judge_good_rate"] == 1.0
    assert rep["calibration"]["accuracy"] == 0.5     # always-GOOD judge on a 50/50 calibration set


async def test_streaming_run_measures_ttft_and_scores_the_same_text(client):
    items = load_items(["classification", "factual_qa"])[:20]
    plain = await run_eval(client, items, "baseline", concurrency=4)
    streamed = await run_eval(client, items, "baseline", concurrency=4, stream=True)
    assert [r["passed"] for r in plain] == [r["passed"] for r in streamed]
    assert all(r["ttft_ms"] is not None and r["ttft_ms"] <= r["latency_ms"] for r in streamed)
    assert all(r["ttft_ms"] is None for r in plain)
