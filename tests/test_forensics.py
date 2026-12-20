"""Forensics: first OBSERVED failure vs INFERRED cause; export and promote."""
import json

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from core.errors import SERVER_ERROR, ProviderError
from core.trace import TraceStore
from forensics.__main__ import main as cli
from forensics.analyze import analyze_run, group_key
from forensics.export import candidate_for, promote, write_candidates
from main import create_app
from tests.conftest import BODY, FakeProvider


def step(n, status=200, served_by="mock-a", attempts=None, error_type=None, snippet="ok", **kw):
    return {"request_id": f"r{n}", "step": n, "status": status, "served_by": served_by,
            "error_type": error_type, "attempts": attempts or [{"provider": served_by, "outcome": "ok"}],
            "response_snippet": snippet, "prompt_hash": "h", "prompt_snippet": "hello", "prompt_full": None,
            "guardrail": None, **kw}


def run(steps, events=()):
    return {"run_id": "run1", "steps": steps, "events": list(events)}


DOWN = [{"provider": "mock-a", "outcome": "server_error"}, {"provider": "mock-b", "outcome": "server_error"}]


def test_clean_run():
    d = analyze_run(run([step(1), step(2)]))
    assert d.outcome == "clean" and d.first_observed_failure is None and not d.inferred_causes


def test_recovered_run_is_not_a_failure():
    att = [{"provider": "mock-a", "outcome": "server_error"}, {"provider": "mock-b", "outcome": "ok"}]
    d = analyze_run(run([step(1), step(2, served_by="mock-b", attempts=att)]))
    assert d.outcome == "recovered" and d.first_observed_failure is None
    assert d.recovered[0].step == 2


def test_first_observed_failure_and_separate_inference():
    att_rec = [{"provider": "mock-a", "outcome": "server_error"}, {"provider": "mock-b", "outcome": "ok"}]
    d = analyze_run(run([step(1), step(2, served_by="mock-b", attempts=att_rec),
                         step(3, 503, None, DOWN, "all_providers_down"), step(4, 503, None, DOWN, "all_providers_down")]))
    f = d.first_observed_failure
    assert f.step == 3 and f.kind == "http_error" and f.evidence["error_type"] == "all_providers_down"
    causes = {c.cause: c for c in d.inferred_causes}
    assert any("every available provider failed" in k for k in causes)
    early = next(c for k, c in causes.items() if "began before" in k)
    assert early.step == 2 and early.confidence == "low"        # an earlier, weaker hypothesis


def test_tool_error_blames_the_earlier_model_step_with_hedged_confidence():
    d = analyze_run(run([step(1, snippet='{"path": "a.txt"}'), step(2, snippet="Sure! I will read it."),
                         step(3)],
                        [{"step": 3, "kind": "tool_error", "detail": {"tool": "read_file"}}]))
    assert d.first_observed_failure.step == 3 and d.first_observed_failure.kind == "tool_error"
    c = d.inferred_causes[0]
    assert c.step == 2 and c.confidence in ("low", "medium") and not c.confirmed


@settings(max_examples=60, deadline=None)
@given(st.lists(st.sampled_from(["ok", "down", "tool", "recovered"]), min_size=1, max_size=8))
def test_invariants_hold_for_any_run(kinds):
    steps, events = [], []
    for i, k in enumerate(kinds, 1):
        if k == "down":
            steps.append(step(i, 503, None, DOWN, "all_providers_down"))
        elif k == "recovered":
            steps.append(step(i, attempts=[{"provider": "mock-a", "outcome": "timeout"},
                                           {"provider": "mock-b", "outcome": "ok"}]))
        else:
            steps.append(step(i))
        if k == "tool":
            events.append({"step": i, "kind": "tool_error", "detail": {}})
    d = analyze_run(run(steps, events))
    bad_steps = [i for i, k in enumerate(kinds, 1) if k in ("down", "tool")]
    assert (d.first_observed_failure.step if d.first_observed_failure else None) == (bad_steps[0] if bad_steps else None)
    for c in d.inferred_causes:                       # never presented as confirmed, always evidenced
        assert c.status == "inferred" and c.confirmed is False and c.confidence in ("low", "medium", "high")
        assert c.reasoning


# ---- end to end through the gateway, the CLI and export ----

@pytest.fixture
def db(tmp_path, settings):
    path = str(tmp_path / "t.db")
    settings.trace_db, settings.admin_token = path, "adm"
    boom = ProviderError("mock-a", SERVER_ERROR, 503)
    c = TestClient(create_app(settings, providers=[FakeProvider("mock-a", [boom] * 4)]))

    def post(rid, step_no):
        return c.post("/v1/chat/completions", json=BODY, headers={
            "x-tenant": "acme", "x-feature": "agent", "x-request-id": rid, "x-run-id": "demo", "x-step": str(step_no)})
    assert post("a", 1).status_code == 503
    c.post("/runs/demo/events", headers={"authorization": "Bearer adm", "x-tenant": "acme"},
           json={"kind": "tool_error", "step": 1, "detail": {"tool": "x"}})
    assert c.get("/runs/demo/diagnosis", headers={"authorization": "Bearer adm"}).json()["outcome"] == "failed"
    return path


def test_cli_find_group_export_promote(db, tmp_path, capsys, monkeypatch):
    assert cli(["find", "--db", db]) == 0
    out = capsys.readouterr().out
    assert "FIRST OBSERVED FAILURE (fact)" in out and "INFERRED (not confirmed" in out
    cli(["group", "--db", db])
    assert "1 failed run(s) of 1" in capsys.readouterr().out

    cand = str(tmp_path / "cands.jsonl")
    cli(["export", "--db", db, "--out", cand])
    cli(["export", "--db", db, "--out", cand])          # idempotent
    recs = [json.loads(line) for line in open(cand)]
    assert len(recs) == 1 and recs[0]["status"] == "needs_human_label" and recs[0]["expected"] is None
    assert recs[0]["snippet_only"] is True

    ds = tmp_path / "ds"
    ds.mkdir()
    with pytest.raises(ValueError, match="truncated"):
        promote(cand, recs[0]["id"], "factual_qa", {"type": "contains"}, "x", dataset_dir=ds)
    item = promote(cand, recs[0]["id"], "factual_qa", {"type": "contains", "any_of": ["x"]}, "x",
                   allow_snippet=True, dataset_dir=ds)
    assert item["label_status"] == "draft" and (ds / "factual_qa.jsonl").exists()
    with pytest.raises(ValueError, match="already promoted"):
        promote(cand, recs[0]["id"], "factual_qa", {}, "x", allow_snippet=True, dataset_dir=ds)


def test_export_redacts_pii(settings, tmp_path):
    settings.trace_db, settings.trace_full_prompts = str(tmp_path / "p.db"), True
    c = TestClient(create_app(settings, providers=[FakeProvider("mock-a", [ProviderError("mock-a", SERVER_ERROR, 503)] * 2)]))
    body = {"messages": [{"role": "user", "content": "write to jane@corp.com about 4111111111111111"}]}
    c.post("/v1/chat/completions", json=body, headers={"x-tenant": "t", "x-feature": "f", "x-request-id": "q1",
                                                       "x-run-id": "pii", "x-step": "1"})
    store = TraceStore(settings.trace_db)
    r = store.get_run("pii")
    cand = candidate_for(analyze_run(r), r)
    assert "jane@corp.com" not in cand["prompt"] and "4111" not in cand["prompt"]
    assert cand["snippet_only"] is False
    assert group_key(analyze_run(r)).startswith("http_error:all_providers_down")
    assert write_candidates([cand], str(tmp_path / "c.jsonl")) == 1
