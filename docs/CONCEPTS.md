# Concepts: one section per subsystem

Each section answers the same questions so you can study it alone:
**Problem / Why it happens / How it works / Why this way / Alternatives / Files / Reproduce / Break it / Interview questions / Exercise.**
Phases 0-1 are here; later sections are appended as each phase lands.

---
## 1. Run tracing (`core/trace.py`, `core/redact.py`, `core/cost.py`)
**Problem.** An agent makes 8 model calls to finish one task. When it fails you have 8 unrelated log
lines and no idea which call mattered.
**Why it happens.** Each HTTP request is independent; the "task" exists only in the caller's head.
**How it works.** The caller sends `x-run-id` and `x-step`. After routing, `main.py::_trace` writes one
`requests` row (status, served_by, cache, tokens, estimated cost, latency, prompt hash + redacted
snippet) and one `attempts` row per provider try. `GET /runs/{id}` joins them in step order.
`POST /runs/{id}/events` lets the agent report what the gateway can't see (tool errors).
**Why this way.** SQLite = zero ops, SQL joins, one file. Prompts are redacted by default because traces
get shared and prompts hold PII. Tracing failures are swallowed (logged): observability must never take
down the request path.
**Alternatives.** OpenTelemetry + a tracing backend (right at scale, heavy here); logs-only (can't join).
**Files.** `core/trace.py` (TraceStore), `core/auth.py` (who may read), `main.py` (`_trace`, `/trace`, `/runs`).
**Reproduce.** Send two requests with the same `x-run-id`, steps 1 and 2, then `curl -H "Authorization: Bearer $ADMIN_TOKEN" localhost:8000/runs/<id>`.
**Break it.** Call `/trace/<id>` with another tenant's key: you get 404 (not 403, so existence doesn't leak). Remove the `ADMIN_TOKEN`: every protected endpoint refuses everyone (closed by default).
**Interview.** (beginner) Why hash a prompt instead of storing it? (mid) Why 404 instead of 403 across tenants? (advanced) How would you shard traces across replicas and keep a run's steps together?
**Exercise.** Delete `core/trace.py::get_run` and rewrite it from the test in `tests/test_trace.py`.

---
## 2. Evals (`evals/`)
**Problem.** "The new prompt feels better" is not evidence. Changes silently make things worse.
**Why it happens.** LLM output is stochastic and quality is multi-dimensional; no compiler catches regressions.
**How it works.** Golden items (`evals/datasets`) → runner sends them through the gateway → deterministic
scorers (`evals/scorers.py`) → pass rates with bootstrap 95% intervals → saved raw JSON + markdown.
`evals/gate.py` compares to a baseline and fails only if the drop is bigger than a threshold, the paired
interval excludes zero, and n is large enough. LLM-judge scores are kept separate (`evals/judge.py`).
**Why this way.** Paired comparison removes item-difficulty noise. Three-condition gate avoids flaky CI
and avoids reacting to noise. Replay cassettes make CI deterministic and free.
**Alternatives.** Single accuracy number (hides uncertainty); LLM-judge only (biased, drifts); promptfoo/ragas (fine, but you'd learn less).
**Files.** `evals/run.py`, `evals/scorers.py`, `evals/stats.py`, `evals/gate.py`, `providers/replay.py`, `evals/make_cassettes.py`.
**Reproduce.** `docs/EVALS.md`.
**Break it.** Run with `--variant worse`: the gate fails with an interval that excludes zero. Run with `--limit 10`: the gate refuses to fail (sample too small).
**Interview.** (beginner) Why bootstrap intervals? (mid) Why paired, and what is McNemar testing? (advanced) The cassette is synthetic: what exactly does a green CI prove?
**Exercise.** Rewrite `paired_bootstrap` and `mcnemar_exact` from the definitions; check against `tests/test_evals_stats.py`.

---
## 3. Forensics (`forensics/`)
**Problem.** A failed run has many symptoms; people blame the last error.
**Why it happens.** Failures propagate: a bad model output at step 2 becomes a tool error at step 3 and a 503 at step 5.
**How it works.** `analyze_run` extracts OBSERVED facts per step (HTTP errors, failed attempts, agent events)
and the first with severity "failure" is the first observed failure. A separate rule set produces INFERRED
causes, each `status=inferred, confirmed=False` with confidence and evidence. Recovered incidents (failover
worked) are listed apart. `export` writes redacted candidates with `needs_human_label`; `promote` turns one
into a golden item only with a human-supplied expectation.
**Why this way.** Confusing "what we saw" with "what we think caused it" is the classic postmortem error.
**Alternatives.** LLM-written root-cause summaries (fluent, unverifiable); pure rule-based alerting (no run context).
**Files.** `forensics/analyze.py`, `forensics/export.py`, `forensics/__main__.py`.
**Reproduce.** `python -m forensics find --db traces.db`.
**Break it.** Edit a rule in `_infer` to return `confirmed=True`: `test_invariants_hold_for_any_run` fails.
**Interview.** (beginner) Observed vs inferred? (mid) Why does promote refuse snippet-only candidates? (advanced) How would you validate the inference rules against ground truth?
**Exercise.** Add a rule for "same prompt hash failed twice" and test it with Hypothesis.

---
## 4. Sliding-window limiter and atomic primitives (`core/limiter.py`, `core/atomic.py`, `core/state.py`)
**Problem.** A "30 per minute" counter that resets on the clock minute lets a caller send 30 at 00:59 and 30 at 01:00.
**Why it happens.** A fixed window forgets history at the boundary.
**How it works.** Keep a log of accepted timestamps; allow a new hit only if fewer than `limit` remain inside
`(now - window, now]`. In Redis the log is a sorted set and the whole decision is one Lua script, so two
replicas cannot both take the last slot. `MemoryStore` has the same logic in pure Python (`window_decide`).
**Why this way.** Exact, simple to explain; Lua gives atomicity without locks.
**Alternatives.** Token bucket (smooth bursts, harder "N per minute" promise); fixed window (cheap, boundary-bursty); leaky bucket.
**Files.** `core/limiter.py`, `core/atomic.py`, `core/state.py::sliding_window`, `core/safety.py::rate_limit_wait`.
**Reproduce.** `pytest tests/test_atomic.py -k 0059` (runs on memory and real Redis).
**Break it.** Change `t > now - window_s` to `>=` in `window_decide`: `test_window_decide_values` fails (mutation testing found this class of bug).
**Interview.** (b) Why is a read-then-write limiter wrong with two replicas? (m) Sorted set vs counter memory cost? (a) How would you rate-limit without Redis round trips per request?
**Exercise.** Write `window_decide` and the Lua script from scratch, then make `tests/test_atomic.py` pass on both.

---
## 5. Tenant budgets (`core/budget.py`)
**Problem.** One tenant can burn the whole token/cost allowance.
**Why.** Provider bills do not know your tenants; "check then charge" races under concurrency.
**How.** `reserve` atomically takes worst-case tokens (prompt estimate + max_tokens) and worst-case cost; `settle` refunds the difference after the answer; `release` refunds all on failure. Denied -> 429 with `x-budget-remaining-*`.
**Why.** Reserving makes overspend impossible by construction. **Alternatives.** Post-hoc billing (overspends), per-request quotas.
**Files.** `core/budget.py`, `core/pipeline.py::_guarded`. **Reproduce.** `TENANT_DAILY_TOKENS=2000` then send requests. **Break.** Replace the atomic `take` by `get` then `set`: `test_concurrent_requests_cannot_overspend_a_budget` fails.
**Interview.** (b) Why reserve? (m) Why integer micro-dollars? (a) What happens to reservations if the process crashes mid-request?
**Exercise.** Add a monthly budget layered over the daily one.

---
## 6. Idempotency and coalescing (`core/idempotency.py`, `core/coalesce.py`)
**Problem.** Clients retry on timeouts; a retry must not run (and bill) twice. Many clients sometimes send the same prompt at once.
**How.** Idempotency: `set_nx` claims `idem:{tenant}:{key}`; same body replays, different body = 422, in-flight duplicates wait. Coalescing: identical in-flight requests share one asyncio Task; clients await a shielded view; the last one to leave cancels the work.
**Why.** `set_nx` gives exactly one winner. Shielding keeps one disconnect from killing others' answers.
**Alternatives.** Client-generated dedupe only; a response cache (Phase 4) which also helps later duplicates, not just concurrent ones.
**Files.** the two modules + `core/pipeline.py::_handle/_complete`. **Break.** Remove `asyncio.shield`: `test_one_client_leaving_does_not_cancel_the_shared_call` fails.
**Interview.** (b) What is an idempotency key? (m) Why store only 200s? (a) Race: owner crashes after `set_nx` but before `finish`.
**Exercise.** Rebuild `Coalescer.run` from memory.

---
## 7. Overload protection: concurrency limit, load shedding, retry budget, hedging (`core/protect.py`, `core/failover.py`)
**Problem.** A slow provider fills your connections; retries multiply load; one slow call ruins p99.
**How.** Per-provider in-flight cap: full => skip (shed), all full => 503 + Retry-After. Retry budget: first attempts earn tokens, retries spend them. Hedging: if a call exceeds `hedge_after_s`, start one backup call on the next healthy provider, take the first success, cancel the loser; capped by a budget.
**Why.** Queueing hides overload; retry storms turn a blip into an outage ("metastable failure"); hedging trades extra load for tail latency.
**Alternatives.** Queue with timeouts, adaptive concurrency (AIMD), always-hedge (doubles cost).
**Files.** `core/protect.py`, `core/failover.py::_hedged`. **Reproduce.** `pytest tests/test_protect.py`. **Break.** Delete the `finally` in `_guarded_call`: slots leak and `test_slot_is_released_when_the_call_is_cancelled` fails.
**Interview.** (b) What is load shedding? (m) Why is the hedge loser's outcome not fed to the breaker? (a) When does hedging make things worse?
**Exercise.** Add an adaptive concurrency limit (AIMD) behind the same interface.

---
## 8. Streaming (`core/streaming.py`, `docs/STREAMING.md`)
**Problem.** Users want tokens as they are produced; failover after partial output corrupts the answer.
**How.** `open_stream` finds a provider that yields a FIRST chunk (retry/failover allowed); `sse_events` forwards the rest, interrupts on idle, cleans up on cancel.
**Why.** The commit point is the only moment a switch is invisible. **Alternatives.** Buffer the whole stream (kills TTFT); resume from the partial text (provider-specific, risky).
**Files.** `core/streaming.py`, mock `stream()` methods, `core/chaos.py` (`break`, `stall`). **Reproduce.** `curl -N -H ... -d '{"stream":true,...}'` then `POST /chaos/mock-a?mode=break`.
**Break.** Add failover inside `sse_events` and `test_mid_stream_break_never_fails_over_and_never_duplicates` fails.
**Interview.** (b) What is SSE? (m) Why can't you fail over mid-stream? (a) How does client cancellation propagate to the provider socket?
**Exercise.** Implement a `stream_options.include_usage` final chunk.

---
## 9. The demo agent and its tools (`agent/`)               
**Problem.** To test run-level tracing you need something that makes many dependent model calls.
**How.** A ~140-line loop: ask the gateway, parse ONE JSON action, run the tool in a `Sandbox`, feed the result back, repeat. Unparseable replies get one repair message; tool errors go back to the model; gateway errors are retried a little then reported.
**Why this way.** JSON-in-content works with any model (and with the mock); OpenAI `tool_calls` are also understood. Reporting events lets forensics see what the gateway cannot.
**Sandbox honesty.** `Sandbox._resolve` uses `realpath` and `commonpath` to refuse anything outside the root, including symlinks. It is NOT a security boundary against a determined attacker (races, hard links, process permissions).
**Files.** `agent/tools.py`, `agent/loop.py`. **Break it.** Replace `realpath` with `abspath`: the symlink tests fail.
**Interview.** (b) Why resolve symlinks before comparing paths? (m) What is TOCTOU? (a) How would you really sandbox model-written file operations?
**Exercise.** Add a `delete_file` tool with the same confinement and write its escape tests first.

---
## 10. Benchmarking protections (`bench/`)              
**Problem.** Claims like "failover helps" need numbers on the same workload with and without the feature.
**How.** Same tasks, same seeded mistakes, protections ON vs OFF, N repeats; compare *pairs*. Report intervals, not just means; keep raw runs.
**Why this way.** Pairing cancels task difficulty; seeded mocks make the experiment reproducible; labelling "simulated" keeps it honest.
**Alternatives.** Real-provider load tests (cost, nondeterminism, rate limits), synthetic latency histograms only (miss agent-level effects).
**Reproduce.** `docs/BENCH.md`. **Break it.** Set `--mistake-rate 0.5` and watch pass rates fall even with no faults.
**Interview.** (b) Why repeat runs? (m) Why McNemar? (a) Which scenarios could never improve, and why does the table keep them?
**Exercise.** Add a scenario where both providers are flaky and predict the result before running it.

---
## 11. Caching: exact first, semantic with care (`core/cache.py`, `core/embed.py`)               
**Problem.** Repeated prompts cost money and time; paraphrases are "almost" repeats.
**How.** Key = namespace (tenant, feature, trust, system prompt, sampling) + user text. Exact hit: hash lookup. Semantic hit: embed the text, find the nearest cached vector in the same namespace, reuse if cosine >= threshold.
**Why it is dangerous.** "Capital of France" vs "capital of Spain" embed close together. A wrong hit returns a confident wrong answer *without any error*. That is why semantic matching is opt-in, why the threshold comes from the sweep (`evals/semantic_eval.py`), and why the numbers (even for a real embedder) argue for leaving it off until you measure your own traffic.
**Alternatives.** Cache only exact (safest); cache with a verifier model (cost); per-feature allow-lists.
**Break it.** Set `CACHE_SEMANTIC=true` with threshold 0.5 and ask for France then Spain.
**Interview.** (b) Why does the namespace include the system prompt? (m) Define precision, recall and wrong-hit rate for a cache. (a) Why can a cache leak data across tenants and how is it prevented here?
**Exercise.** Add a per-tenant max-entries quota and a test that one tenant cannot evict another's entries.

## 12. Cost-aware routing and cascades (`core/router.py`, `core/catalog.py`)
**Problem.** Easy prompts do not need the expensive model.
**How.** Score the prompt (length, code, JSON, constraints, reasoning words, questions). Below the threshold go cheap, else strong. The other tier remains failover. A cascade tries cheap, validates the reply, and escalates only if it is invalid.
**Trade-off.** Cascade pays twice on escalation and cannot see fluent wrong answers. Routing quality is only as good as the score; wrong in the cheap direction = silent quality loss, so measure with an eval (`evals/route_eval.py`, synthetic here).
**Headers.** `x-routing-reason`, `x-cost-estimate-usd`. Prices are config placeholders ("verify before quoting").
**Interview.** (b) Why keep the strong tier in the failover list? (m) When does a cascade cost more than always-strong? (a) How would you detect that the router is drifting?
**Exercise.** Add a `max_cost_usd` per-request rule that forces the cheap tier.

## 13. A learned router, trained offline (`ml/`)                 
**Problem.** Hand-weighted scores are guesses; labelled outcomes can tune them.
**How.** `ml/train_router.py` (PyTorch, offline) fits a tiny net to predict "cheap tier would have been correct" from the same features, saves JSON; `core/ml_router.py` runs it in plain Python. A test proves both implementations agree.
**Honest limit.** The labels here come from synthetic cassettes, so the evaluation shows the *pipeline*, not that a learned router would beat the heuristic on real traffic. Held-out split, swept thresholds, raw results saved.
**Interview.** (b) Why train offline, serve without PyTorch? (m) Why a held-out split? (a) What breaks when the training distribution drifts?
**Exercise.** Replace the hidden layer with logistic regression and compare on the same split.

---
## 14. Prompt versions, canaries and automatic rollback (`core/prompts.py`)
**Problem.** A prompt change is a deployment. A bad one degrades every answer, silently, and nobody sees an error.
**How.** Register versions; send a % of callers to the candidate by a *stable hash* (same caller, same variant); record ok/not-ok per variant; once both have `min_samples` outcomes, a one-sided two-proportion z-test asks "is the candidate worse than stable?". p < alpha means roll back to stable and record why.
**Why this way.** Hash split: no flip-flopping inside a conversation, no state needed. Minimum sample: tiny samples make wild rates. One-sided: we only act on "worse", never on "different".
**Tradeoffs and limits.** Testing after every request is *peeking*: it raises the chance of a false rollback above alpha (a sequential test or alpha-spending would fix that). "ok" is only what the gateway can check (HTTP success, guardrail pass, valid JSON when asked), not answer quality. Outcomes are in memory per replica (not shared; lost on restart). Streaming requests do not report outcomes.
**Reproduce.** `POST /demo/canary` (mock, simulated) or `tests/test_guardrails_prompts.py::test_gateway_canary_rolls_back_a_bad_prompt_end_to_end`.
**Break it.** Set `min_samples` to 2 and watch random rollbacks.
**Interview.** (b) Why a stable hash instead of random? (m) Why a minimum sample? (a) What is the peeking problem and how would you fix it?
**Exercise.** Implement an alpha-spending rule so the overall false-rollback rate stays at 5%.

## 15. Guardrails (`core/guardrails.py`)           
**Problem.** Callers paste secrets; users try to hijack the model; models return PII or broken JSON.
**How.** Input rules (injection phrases, email/phone/SSN/Luhn-valid cards, API-key shapes) and output rules (PII, secrets, invalid JSON when asked). Modes: off, flag (default: header `x-guardrail` + metrics), block (400 for input, 422 for output). Findings keep only `kind:rule`, never the matched text.
**Measured limits.** `docs/results/guardrails-eval.md`: canonical injection phrasing and detectable PII are caught; paraphrases, typos, other languages, base64 and spelled-out digits are missed (shown on purpose); one false positive on a benign prompt. A regex layer is a seatbelt.
**Alternatives.** A classifier or a second LLM (better recall, costs latency, can itself be attacked); allow-listing output formats; strict tool permissions (the real defence against injection is least privilege, not detection).
**Interview.** (b) Why not log the matched text? (m) Flag vs block: when each? (a) Why can't detection alone stop prompt injection?
**Exercise.** Add a rule for IBAN numbers with a checksum and add 5 positive and 5 negative examples.
