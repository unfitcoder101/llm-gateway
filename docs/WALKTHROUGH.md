# Walkthrough: follow four requests through the code

Everything here runs offline against **mock** providers in one process (SIMULATED failures, nothing real).
Each section: read the code path, **write your prediction on paper**, run the command, compare. A wrong prediction
is the point: that is where you learn something.

Setup once: `cd ~/dev/llm-gateway` and use `.venv/bin/python` (or `source .venv/bin/activate`).
Runner: `scripts/walkthrough.py` (prints the app's own responses and trace; invents nothing).

---

## (a) A normal request

**Path through the code**
1. `main.py` `create_app()` wires settings, providers, the `HealthGate`, the trace store and a `Pipeline`; the route
   `POST /v1/chat/completions` hands the request to `Pipeline.chat` (`core/pipeline.py`).
2. `Pipeline._handle`: required headers checked by `core/headers.py` (`missing_header`, `too_long_header`,
   `run_headers`); body clamped by `core/safety.py` (`clamp_body`); caller identified (`core/auth.py`).
3. `Pipeline._guarded` takes the rate limit (`core/limiter.py` `window_decide`, run atomically by `core/state.py`),
   daily cap and budgets (`core/budget.py`), then `Pipeline._complete` (cache lookup, routing plan from
   `core/router.py`, guardrails, contract detection from `core/contract.py`).
4. `core/failover.py` `route()` walks the providers in order; here the first answers (`_call_once`).
5. `Pipeline._trace` stores the request (`core/trace.py` `TraceStore`) and the response gets `x-served-by`,
   `x-cost-estimate-usd`, `x-cache`, `x-guardrail`, `x-routing-reason` headers.

**Predict:** which provider serves it? how many attempts are in the trace? what is `x-cache`, and why that value?

**Run:** `.venv/bin/python -m scripts.walkthrough normal`

**Compare / dig deeper:** (1) Remove `x-feature` in `scripts/walkthrough.py` and rerun: which code returns the 400
and what does it name? (`core/headers.py`). (2) The reply says `[mock]`: find where that label comes from
(`providers/mock.py`). (3) Same request through real curl: `.venv/bin/uvicorn main:create_app --factory --port 8000`,
then `curl -si localhost:8000/v1/chat/completions -H 'content-type: application/json' -H 'x-tenant: me' -H 'x-feature: tour' -H 'x-request-id: w-1' -d '{"messages":[{"role":"user","content":"hi"}]}'`
(stop the server with Ctrl-C).

---

## (b) Failover

**Path:** same as (a) up to `core/failover.py` `route()`. Then, per provider:
`HealthGate.skip_reason` (`core/health.py`: 429 cooldown first, then breaker `Breaker.allow` in `core/breaker.py`)
-> `_guarded_call` -> `_call_once` (turns exceptions into an `Attempt` with an outcome) -> retry the same provider
on `timeout`/`server_error` (`RETRYABLE`, `backoff_delay`) -> next provider -> `HealthGate.record` feeds every
outcome to `Breaker.record`. Chaos is injected by `core/chaos.py` `ChaosProvider` (mode `fail` raises a 503).

**Predict, before running:**
1. mock-a is failing. How many attempts will the trace list for request 1, and in what order?
2. After how many failed requests will mock-a's breaker open? (`Breaker`: window 10, min 5 samples, ratio 0.5.
   Each request here records TWO failures for mock-a because of the retry.)
3. In request 8, will mock-a be called at all? What outcome string will the trace show?

**Run:** `.venv/bin/python -m scripts.walkthrough failover`

**Compare:** request 1 shows mock-a twice then mock-b. The status table shows the breaker `open`; request 8 shows
`skipped_breaker_open`. If your count of requests-to-open was off, recount with the retry: that is the lesson.
**Then:** open `tests/test_slice4_breaker.py::test_opens_at_50_percent_of_last_10` and make it fail by changing
`failure_ratio` in `core/breaker.py` (revert afterwards with `git checkout core/breaker.py`).
Also read why a 429 is different: `docs/results/experiments.json` (429 section) and `tests/test_429_cooldown.py`.

---

## (c) A stream that breaks mid-way

**Path:** `Pipeline._stream` (`core/pipeline.py`) -> `core/streaming.py` `open_stream()` tries providers until one
yields a FIRST chunk (this part can fail over, because the client has seen nothing) -> `sse_events()` writes the
role chunk: that is the **commit point**. After it, a failure cannot be hidden: `sse_events` emits an explicit
`stream_interrupted` error event and `[DONE]` instead of switching providers (switching would duplicate or
contradict text the client already has). Chaos mode `break` fails after `BREAK_AFTER` chunks (`core/chaos.py`).

**Predict:**
1. The HTTP status line: 200 or 503? Why?
2. Which provider is in `x-served-by`? Will mock-b ever be tried?
3. What does the client's last event look like, and is there a `finish_reason: "stop"` chunk?
4. What will the trace say: `error_type`? Will `attempts` show a failure for mock-a? (Hint: what do `attempts` cover?)

**Run:** `.venv/bin/python -m scripts.walkthrough stream`

**Compare:** status 200 (already committed), served by mock-a, an error event then `[DONE]`, trace
`error_type: stream_interrupted` while `attempts` only says mock-a `ok` (it opened fine). **Then:** read
`tests/test_streaming.py::test_mid_stream_break_never_fails_over_and_never_duplicates`, and note the limit that
contracts/guardrails cannot validate a stream before commit (`x-contract: unvalidated-stream`, `docs/adr/0008-bad-output.md`).

---

## (d) An agent run that fails and is diagnosed

**Path:** `core/demo.py` `run_demo()` builds a private app (`bench/run.py` `make_app`), sets chaos, and runs the
mock agent (`agent/loop.py` `run_agent`) which calls the gateway with `x-run-id` and `x-step` (parsed by
`core/headers.py` `run_headers`), so `core/trace.py` can group requests into a run (`TraceStore.get_run`).
The diagnosis is `forensics/analyze.py` `analyze_run()`: it first collects **observations** (`_step_observations`),
takes the earliest failure as `first_observed_failure`, and only then adds **inferences** (`_infer`), always
`confirmed: false`. Protections off = one provider, no retries, no contract checks; on = failover and the rest.

**Predict:**
1. With protections OFF and the provider down, does the run pass? At which step is the first observed failure,
   and what is its `kind`?
2. What does the tool claim about the CAUSE, and how confident is it? Why must it say "inferred"?
3. Same run with protections ON: pass or fail, and does it take more or fewer steps?

**Run:** `.venv/bin/python -m scripts.walkthrough agent`

**Compare:** protections off fails at step 1 with `http_error` / `all_providers_down`; the inferred cause is
labelled `confirmed: false`; protections on passes. **Then:** the same data from the CLI path:
`python -m forensics find --db <traces.db>` (see `docs/CONCEPTS.md` section 3), and export a failed run to the regression
set with `python -m forensics export` (candidates need a human label: `python -m evals.review`).
Finally rewrite `analyze_run`'s first-failure logic yourself: `exercises/first_failure/`.

---

## After the four: rewrite from memory
`exercises/README.md` lists five exercises (headers, limiter, breaker, failover loop, first-failure finder), each with a
plain-English spec and a test file that imports YOUR implementation. Order: headers, limiter, breaker, failover, first-failure.
