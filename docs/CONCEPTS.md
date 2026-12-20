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
