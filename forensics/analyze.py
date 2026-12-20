"""Run forensics: find the FIRST step that went wrong, and say what probably caused it.

Two things are kept strictly apart:

  OBSERVED  - a fact in the trace: "step 3 returned 503 all_providers_down",
              "agent reported a tool_error at step 4". Every observation points at a step
              and carries the raw evidence (request id, attempt outcomes, event detail).
  INFERRED  - a hypothesis about WHY: "mock-a outage". Always labelled status="inferred",
              confirmed=False, with a confidence (low/medium/high) and the evidence it rests
              on. Nothing here is ever presented as confirmed; only a human can confirm.

The first OBSERVED failure and the earliest INFERRED cause can be different steps: a model
returning malformed JSON at step 2 (not seen as a failure by the gateway) can cause a tool
error at step 3. We report both, and say which is which.

Severity: "failure" = the run's caller saw a problem (HTTP error, tool error, verifier fail,
bad output, guardrail block). "recovered" = a provider attempt failed but failover or a retry
still produced an answer: the gateway healed it; still useful context.
"""
from dataclasses import asdict, dataclass, field

FAIL_EVENTS = {"tool_error", "verifier_fail", "bad_output", "agent_error"}


@dataclass
class Observation:
    step: int
    severity: str          # "failure" | "recovered"
    kind: str              # http_error | provider_attempt_failed | tool_error | ...
    summary: str
    evidence: dict = field(default_factory=dict)


@dataclass
class Inference:
    cause: str
    step: int              # the step the cause is believed to sit at
    confidence: str        # low | medium | high
    reasoning: str
    evidence: list[dict] = field(default_factory=list)
    status: str = "inferred"
    confirmed: bool = False


@dataclass
class Diagnosis:
    run_id: str
    outcome: str                         # "failed" | "recovered" | "clean"
    steps: int
    first_observed_failure: Observation | None
    inferred_causes: list[Inference]
    recovered: list[Observation]
    observations: list[Observation]

    def to_dict(self) -> dict:
        return asdict(self)


def _step_observations(step: dict, events: list[dict]) -> list[Observation]:
    n = step["step"] if step["step"] is not None else -1
    obs: list[Observation] = []
    attempts = step.get("attempts", [])
    bad = [a for a in attempts if a["outcome"] not in ("ok",) and not a["outcome"].startswith("skipped")]
    skipped = [a for a in attempts if a["outcome"].startswith("skipped")]
    ev_base = {"request_id": step["request_id"], "served_by": step["served_by"]}
    if step["status"] and step["status"] >= 400:
        obs.append(Observation(n, "failure", "http_error",
                               f"step {n} returned HTTP {step['status']} ({step['error_type']})",
                               {**ev_base, "status": step["status"], "error_type": step["error_type"],
                                "attempts": attempts}))
    elif bad:
        obs.append(Observation(n, "recovered", "provider_attempt_failed",
                               f"step {n}: {len(bad)} provider attempt(s) failed but a later one answered "
                               f"({step['served_by']})", {**ev_base, "attempts": attempts}))
    if skipped and not (step["status"] and step["status"] >= 400):
        obs.append(Observation(n, "recovered", "provider_skipped",
                               f"step {n}: skipped {[a['provider'] for a in skipped]} "
                               f"({skipped[0]['outcome']})", {**ev_base, "attempts": attempts}))
    if step.get("guardrail") and step["guardrail"] not in ("none", "pass"):
        obs.append(Observation(n, "failure" if "block" in step["guardrail"] else "recovered",
                               "guardrail", f"step {n}: guardrail {step['guardrail']}",
                               {**ev_base, "guardrail": step["guardrail"]}))
    for e in events:
        if e["step"] == n and e["kind"] in FAIL_EVENTS:
            obs.append(Observation(n, "failure", e["kind"], f"step {n}: agent reported {e['kind']}",
                                   {"event": e["detail"], "kind": e["kind"]}))
    return obs


def _infer(first: Observation, steps: list[dict], all_obs: list[Observation]) -> list[Inference]:
    out: list[Inference] = []
    ev = first.evidence
    by_step = {s["step"]: s for s in steps}

    if first.kind == "http_error":
        et = ev.get("error_type")
        attempts = ev.get("attempts", [])
        failing = [a for a in attempts if a["outcome"] in ("server_error", "timeout")]
        if et == "all_providers_down":
            names = sorted({a["provider"] for a in attempts})
            out.append(Inference(
                f"every available provider failed ({', '.join(names)})", first.step,
                "high" if failing else "medium",
                "All providers were tried or skipped and none answered. This is the gateway's own "
                "view; whether the cause is a real outage, chaos injection or a network fault is "
                "not visible in the trace.", [{"attempts": attempts}]))
        elif et == "provider_auth_error":
            out.append(Inference("gateway credentials rejected by a provider (bad or expired key)",
                                 first.step, "high", "401/403 from the provider; failover is "
                                 "deliberately disabled for auth errors.", [{"attempts": attempts}]))
        elif et in ("rate_limited", "daily_cap_reached"):
            out.append(Inference("caller hit a gateway limit", first.step, "high",
                                 f"gateway returned {et}", [{"status": ev.get("status")}]))
        elif et == "provider_rejected_request":
            out.append(Inference("the request itself was rejected by the provider (malformed or "
                                 "unrecorded in replay)", first.step, "medium",
                                 "a 4xx stopped routing", [{"attempts": attempts}]))
        # Was a provider already struggling earlier in the run?
        earlier = [o for o in all_obs if o.step < first.step and o.kind in
                   ("provider_attempt_failed", "provider_skipped")]
        if earlier:
            provs = sorted({a["provider"] for o in earlier for a in o.evidence["attempts"]
                            if a["outcome"] != "ok"})
            out.append(Inference(f"degradation of {', '.join(provs)} began before the failure",
                                 earlier[0].step, "low",
                                 "provider attempts failed or were skipped in earlier steps; this "
                                 "is correlation in time, not proof of cause.",
                                 [{"step": o.step, "request_id": o.evidence["request_id"]}
                                  for o in earlier]))
    elif first.kind in ("tool_error", "bad_output", "verifier_fail", "agent_error"):
        prev = by_step.get(first.step - 1)
        prev_bad = [o for o in all_obs if o.step == first.step - 1]
        if first.kind == "tool_error" and prev is not None:
            snippet = prev.get("response_snippet") or ""
            looks_json = snippet.strip().startswith(("{", "["))
            out.append(Inference(
                "the model's previous output was malformed or invalid" if not looks_json or prev_bad
                else "the model chose arguments the tool rejected", first.step - 1,
                "medium" if prev_bad else "low",
                "A tool error follows a model step. The gateway cannot see tool semantics, so "
                "this is inferred from ordering and the previous response only.",
                [{"previous_request_id": prev["request_id"],
                  "previous_response_snippet": snippet}]))
        else:
            out.append(Inference("agent or model logic error; no infrastructure fault observed "
                                 "at or before this step", first.step, "low",
                                 "no failed provider attempts or HTTP errors precede this step.",
                                 [{"event": ev.get("event")}]))
    return out


def analyze_run(run: dict) -> Diagnosis:
    steps = run["steps"]
    events = run.get("events", [])
    obs: list[Observation] = []
    for s in steps:
        obs += _step_observations(s, events)
    obs.sort(key=lambda o: (o.step, 0 if o.severity == "failure" else 1))
    failures = [o for o in obs if o.severity == "failure"]
    recovered = [o for o in obs if o.severity == "recovered"]
    first = failures[0] if failures else None
    inferred = _infer(first, steps, obs) if first else []
    inferred.sort(key=lambda i: i.step)  # earliest believed cause first
    outcome = "failed" if first else ("recovered" if recovered else "clean")
    return Diagnosis(run["run_id"], outcome, len(steps), first, inferred, recovered, obs)


def group_key(d: Diagnosis) -> str | None:
    """Stable label used to cluster failures across runs."""
    f = d.first_observed_failure
    if f is None:
        return None
    detail = f.evidence.get("error_type") or f.kind
    prov = ",".join(sorted({a["provider"] for a in f.evidence.get("attempts", [])
                            if a["outcome"] not in ("ok",)})) or "-"
    return f"{f.kind}:{detail}:{prov}"
