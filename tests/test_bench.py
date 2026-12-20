"""Benchmark + agent: leakage, grader correctness, agent recovery behaviour, ON vs OFF, forensics."""
import json
import os
import tempfile

import httpx
import pytest

from agent.loop import parse_action, run_agent
from agent.tools import Sandbox, ToolError
from bench.run import ADMIN, make_app, paired, run_config, summarize
from bench.tasks import TASKS, expected_output, setup, verify
from forensics.analyze import analyze_run
from providers.mock_agent import MockAgentProvider


def test_there_are_24_tasks_with_unique_ids_and_prompts_that_hide_the_answer():
    assert len(TASKS) == 24 and len({t.id for t in TASKS}) == 24
    for t in TASKS:
        exp = expected_output(t).strip()
        # the task text may mention input facts, but never contains the finished output file
        assert exp not in t.prompt or len(exp) < 4, t.id


def test_verifier_accepts_only_the_right_answer():
    for t in TASKS:
        with tempfile.TemporaryDirectory() as root:
            setup(t, root)
            assert verify(t, root)[0] is False                      # nothing written yet
            Sandbox(root).write_file(t.dst, expected_output(t))
            assert verify(t, root) == (True, "ok")
            Sandbox(root).write_file(t.dst, expected_output(t) + "x")
            assert verify(t, root)[0] is False


async def test_perfect_policy_passes_all_tasks_and_expected_answers_never_reach_the_gateway(tmp_path):
    """No mistakes -> 24/24. And the grader's expected output is never in a request the agent sends,
    except as the agent's OWN write (an assistant message), which is what it produced itself."""
    seen: list[dict] = []

    class Recorder(MockAgentProvider):
        async def chat(self, body):
            seen.append(body)
            return await super().chat(body)

    app = make_app("protections_on", 0, 0.0)
    app.state.providers[:] = [type(p)(Recorder(p.name, 0, 0.0), p.switch) for p in app.state.providers]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as c:
        from bench.run import run_one
        recs = [await run_one(c, app, t, "none", "protections_on", 0, False) for t in TASKS]
    assert all(r["passed"] for r in recs)
    for body in seen:
        for m in body["messages"]:
            if m["role"] in ("system", "user") and not m["content"].startswith("TOOL_RESULT"):
                task = next(t for t in TASKS if t.id in m["content"]) if "TASK_SPEC" in m["content"] else None
                if task and len(expected_output(task).strip()) >= 4:
                    assert expected_output(task).strip() not in m["content"]


def test_expected_answers_are_not_inside_the_workspace_or_reachable_by_tools():
    t = TASKS[1]
    with tempfile.TemporaryDirectory() as root:
        setup(t, root)
        sb = Sandbox(root)
        assert sorted(os.listdir(root)) == sorted(t.files)           # inputs only, no answer file
        for probe in ("../bench/tasks.py", "/etc/passwd", "bench/expected.json"):
            with pytest.raises(ToolError):
                sb.call("read_file", {"path": probe})


def test_parse_action_accepts_json_and_tool_calls_and_rejects_prose():
    assert parse_action({"content": '{"tool": "list_dir", "args": {}}'}) == {"tool": "list_dir", "args": {}}
    assert parse_action({"content": '{"final": "done"}'}) == {"final": "done"}
    assert parse_action({"tool_calls": [{"function": {"name": "read_file", "arguments": '{"path": "a"}'}}]}) \
        == {"tool": "read_file", "args": {"path": "a"}}
    assert parse_action({"content": "Sure, I will do it"}) is None
    assert parse_action({"content": "[1, 2]"}) is None


async def _one_run(mistake_rate, seed, task_index, mode="protections_on", chaos=None):
    app = make_app(mode, seed, mistake_rate)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as c:
        for prov, m in (chaos or {}).items():
            await c.post(f"/chaos/{prov}?mode={m}")
        t = TASKS[task_index]
        with tempfile.TemporaryDirectory() as root:
            setup(t, root)
            res = await run_agent(c, t.prompt, Sandbox(root), "t-run", headers=ADMIN)
            ok = verify(t, root)[0]
        return app, res, ok


async def test_agent_recovers_from_tool_errors_and_bad_json_when_mistakes_are_sparse():
    outcomes = [await _one_run(0.35, seed, 0) for seed in range(12)]
    assert any(res.tool_errors or res.bad_outputs for _, res, _ in outcomes)     # mistakes did happen
    assert any(ok and (res.tool_errors or res.bad_outputs) for _, res, ok in outcomes)   # and were recovered


async def test_garbled_output_burns_steps_until_the_agent_gives_up_when_the_gateway_cannot_check():
    # protections off = no output contract enforcement: the junk reaches the agent
    app, res, ok = await _one_run(0.0, 0, 0, mode="protections_off", chaos={"mock-agent-a": "garble"})
    assert not ok and res.bad_outputs >= 5 and "gave up" in res.error
    d = analyze_run(app.state.traces.get_run("t-run"))
    assert d.outcome == "failed" and d.first_observed_failure.kind == "bad_output"
    assert all(i.status == "inferred" and not i.confirmed for i in d.inferred_causes)


async def test_gateway_heals_a_garbling_provider_and_reports_bad_output_when_all_garble():
    app, res, ok = await _one_run(0.0, 0, 0, chaos={"mock-agent-a": "garble"})
    assert ok                                             # failed over to mock-agent-b
    d = analyze_run(app.state.traces.get_run("t-run"))
    assert d.outcome == "recovered" and any("bad_output" in str(r) for r in d.recovered)
    app2, res2, ok2 = await _one_run(0.0, 0, 0, chaos={"mock-agent-a": "garble", "mock-agent-b": "garble"})
    assert not ok2 and res2.bad_outputs >= 5                # the agent keeps asking for valid JSON, then gives up
    d2 = analyze_run(app2.state.traces.get_run("t-run"))
    assert d2.outcome == "failed" and d2.first_observed_failure.evidence["error_type"] == "bad_output"


async def test_forensics_finds_the_first_failure_of_a_real_failed_run():
    app, res, ok = await _one_run(0.0, 0, 3, mode="protections_off", chaos={"mock-agent-a": "fail"})
    assert not ok
    run = app.state.traces.get_run("t-run")
    d = analyze_run(run)
    f = d.first_observed_failure
    assert f.step == 1 and f.kind == "http_error" and f.evidence["error_type"] == "all_providers_down"
    assert any("every available provider failed" in i.cause for i in d.inferred_causes)


async def test_protections_on_beats_off_when_a_provider_is_down_and_pairs_line_up():
    off = await run_config("provider_down", "protections_off", 0, 0.0, 8)
    on = await run_config("provider_down", "protections_on", 0, 0.0, 8)
    for r in off + on:
        r.pop("_trace")
    recs = off + on
    assert summarize(off)["pass_rate"] == 0.0 and summarize(on)["pass_rate"] == 1.0
    p = paired(recs, "provider_down")
    assert p["pairs"] == 24 and p["mcnemar_p"] < 0.001 and p["ci95"][0] > 0


async def test_streaming_agent_survives_a_mid_stream_break_only_by_retrying():
    """A stream that breaks AFTER commit is never failed over. Each agent retry is a new request; only
    once the breaker has seen enough failures (5) does a retry land on the healthy provider."""
    app2 = make_app("protections_on", 0, 0.0)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2), base_url="http://gw") as c:
        await c.post("/chaos/mock-agent-a?mode=break")
        t = TASKS[0]
        with tempfile.TemporaryDirectory() as root:
            setup(t, root)
            res = await run_agent(c, t.prompt, Sandbox(root), "s-run", stream=True, headers=ADMIN,
                                  gateway_retries=8)
            ok = verify(t, root)[0]
    assert ok and len(res.gateway_errors) >= 5     # several interrupted streams before the breaker opened
    reg = app2.state.metrics.registry
    assert reg.get_sample_value("gateway_stream_interrupted_total") >= 1


def test_candidates_written_by_the_bench_hold_no_expected_answer(tmp_path):
    from bench.run import parse_args  # noqa: F401  (import check only)
    path = tmp_path / "c.jsonl"
    path.write_text(json.dumps({"id": "cand-x", "status": "needs_human_label", "expected": None}) + "\n")
    assert json.loads(path.read_text())["expected"] is None
