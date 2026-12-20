from exercises._target import target

analyze_run = target("exercises.first_failure.my_first_failure", "forensics.analyze").analyze_run
DOWN = [{"provider": "mock-a", "outcome": "server_error"}, {"provider": "mock-b", "outcome": "server_error"}]
RECOVERED = [{"provider": "mock-a", "outcome": "server_error"}, {"provider": "mock-b", "outcome": "ok"}]
SKIPPED = [{"provider": "mock-a", "outcome": "skipped_breaker_open"}, {"provider": "mock-b", "outcome": "ok"}]


def step(n, status=200, served_by="mock-a", attempts=None, error_type=None, guardrail=None):
    return {"request_id": f"r{n}", "step": n, "status": status, "served_by": served_by, "error_type": error_type,
            "attempts": attempts or [{"provider": served_by, "outcome": "ok"}], "response_snippet": "ok",
            "guardrail": guardrail}


def run(steps, events=()):
    return {"run_id": "run-x", "steps": steps, "events": list(events)}


def test_clean_run():
    d = analyze_run(run([step(1), step(2)]))
    assert d.run_id == "run-x" and d.outcome == "clean" and d.first_observed_failure is None and not d.recovered


def test_recovered_failover_is_not_a_failure():
    d = analyze_run(run([step(1), step(2, served_by="mock-b", attempts=RECOVERED)]))
    assert d.outcome == "recovered" and d.first_observed_failure is None
    assert [(o.step, o.kind) for o in d.recovered] == [(2, "provider_attempt_failed")]


def test_a_skipped_provider_is_a_recovery_too():
    d = analyze_run(run([step(1, served_by="mock-b", attempts=SKIPPED)]))
    assert d.outcome == "recovered" and [(o.step, o.kind) for o in d.recovered] == [(1, "provider_skipped")]


def test_http_error_is_the_first_failure():
    d = analyze_run(run([step(1), step(2, 503, None, DOWN, "all_providers_down"), step(3, 503, None, DOWN, "all_providers_down")]))
    f = d.first_observed_failure
    assert d.outcome == "failed" and (f.step, f.kind) == (2, "http_error")


def test_a_failing_step_adds_no_recovery_for_itself():
    d = analyze_run(run([step(1, 503, None, DOWN + [{"provider": "c", "outcome": "skipped_cooldown"}], "all_providers_down")]))
    assert d.recovered == []


def test_agent_event_failure_while_the_gateway_said_200():
    d = analyze_run(run([step(1), step(2), step(3)], [{"step": 3, "kind": "tool_error", "detail": {"tool": "read_file"}}]))
    f = d.first_observed_failure
    assert d.outcome == "failed" and (f.step, f.kind) == (3, "tool_error")


def test_earliest_step_wins_even_if_it_is_an_agent_event():
    d = analyze_run(run([step(1), step(2), step(3, 503, None, DOWN, "all_providers_down")],
                        [{"step": 2, "kind": "bad_output", "detail": {}}]))
    assert (d.first_observed_failure.step, d.first_observed_failure.kind) == (2, "bad_output")


def test_same_step_gateway_failure_comes_before_the_agent_event():
    d = analyze_run(run([step(1, 503, None, DOWN, "all_providers_down")], [{"step": 1, "kind": "agent_error", "detail": {}}]))
    assert d.first_observed_failure.kind == "http_error"


def test_every_failure_event_kind_counts_and_other_events_do_not():
    for kind in ("tool_error", "verifier_fail", "bad_output", "agent_error"):
        d = analyze_run(run([step(1)], [{"step": 1, "kind": kind, "detail": {}}]))
        assert d.first_observed_failure.kind == kind
    d = analyze_run(run([step(1)], [{"step": 1, "kind": "note", "detail": {}}, {"step": 9, "kind": "tool_error", "detail": {}}]))
    assert d.first_observed_failure is None and d.outcome == "clean"      # event for a step that does not exist is ignored


def test_a_recovery_before_a_failure_does_not_hide_it_and_stays_listed():
    d = analyze_run(run([step(1, served_by="mock-b", attempts=RECOVERED), step(2, 503, None, DOWN, "all_providers_down")]))
    assert d.outcome == "failed" and d.first_observed_failure.step == 2
    assert [o.step for o in d.recovered] == [1]


def test_steps_given_out_of_order_still_find_the_lowest_step():
    d = analyze_run(run([step(3, 503, None, DOWN, "all_providers_down"), step(1), step(2, 429, None, [], "rate_limited")]))
    assert d.first_observed_failure.step == 2


def test_no_steps():
    assert analyze_run(run([])).outcome == "clean"
