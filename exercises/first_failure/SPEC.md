# Exercise 5: first-failure finder

When an agent run goes wrong, the first thing to find is WHERE it first went wrong, using only what was
actually observed (never a guess about why).

Write `analyze_run(run)` in `my_first_failure.py`. `run` is a dict `{"run_id", "steps": [...], "events": [...]}`.
Each step is a dict with at least `step` (int), `status` (HTTP status the gateway returned), `served_by`,
`error_type`, `attempts` (list of `{"provider", "outcome"}`), `guardrail` (str or None) and `request_id`.
Each event is `{"step": int, "kind": str, "detail": ...}` reported by the agent about its own tools.

Return an object (a dataclass is fine) with:
- `.run_id`
- `.outcome`: `"failed"` if any FAILURE was observed, else `"recovered"` if any recovery was observed, else `"clean"`
- `.first_observed_failure`: `None`, or an object with `.step` and `.kind` of the EARLIEST failure
  (lowest step number; ties: the failure that comes from the gateway response before one from an agent event)
- `.recovered`: list of recovery observations, each with `.step` and `.kind`

## What counts as an observation, per step
- FAILURE `kind="http_error"`: the step's `status` is 400 or more.
- RECOVERED `kind="provider_attempt_failed"`: status is below 400 (or missing) but some attempt has an outcome
  that is not `"ok"` and does not start with `"skipped"` (a provider failed and a later one answered).
- RECOVERED `kind="provider_skipped"`: status below 400 and some attempt outcome starts with `"skipped"`.
  (A step can give both recovered kinds.)
- FAILURE `kind="tool_error"` / `"verifier_fail"` / `"bad_output"` / `"agent_error"`: an agent EVENT with that
  kind whose `step` equals this step. These are failures even when the gateway answered 200.
- A step with a failing HTTP status produces ONLY the `http_error` (no recovered observations for that step).

## The rule that matters
Report only observations. Do NOT output causes. "Step 3's tool failed" is an observation; "because the model
wrote a bad path in step 2" is a guess, and the real tool keeps guesses in a separate list marked "inferred".
(Here you only build the observed part.)
