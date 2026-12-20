"""Smoke test: the fast experiments run and their automatic verdicts agree with the hypotheses."""
import asyncio

from experiments.run import EXPERIMENTS, run, to_markdown


def test_fast_experiments_run_and_report_a_verdict():
    res = asyncio.run(run(["all_down", "bad_canary", "midstream_break"]))
    assert {r["verdict"] for r in res.values()} == {"matched"}
    md = to_markdown(res, "abc123")
    assert "simulated, mock providers" in md and "**Expected:**" in md and "**Measured:**" in md


def test_every_experiment_states_hypothesis_fault_and_expectation():
    for name, e in EXPERIMENTS.items():
        assert all(e[k] for k in ("hypothesis", "fault", "expected", "title")), name
