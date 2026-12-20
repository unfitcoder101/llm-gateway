# Evals: how the harness works and what it can and cannot tell you

## What is here
- `evals/datasets/*.jsonl` — four golden sets (classification, extraction, factual_qa,
  instruction_following), about 40 items each. **Every label is `draft`**: they were written by
  the assistant and no human has reviewed them. Every report prints the unreviewed count.
- `evals/scorers.py` — deterministic checks (exact / contains / regex / JSON-schema / field-level
  extraction / instruction constraints). Repeatable, no model involved.
- `evals/judge.py` — LLM-as-judge, kept **separate** from the deterministic scores.
- `evals/run.py` — runner over HTTP. `evals/gate.py` — regression gate. `evals/stats.py` — bootstrap,
  paired bootstrap, McNemar, two-proportion z.
- `providers/replay.py` + `evals/cassettes/synthetic.jsonl` — the **mock replay** provider.

## Run it (no keys needed)
```bash
PROVIDER_ORDER=mock-replay REPLAY_CASSETTE=evals/cassettes/synthetic.jsonl \
RATE_LIMIT_PER_MIN=100000 DAILY_CAP=1000000 MAX_INPUT_CHARS=10000 REDIS_URL= \
  .venv/bin/uvicorn main:create_app --factory --port 8101 &
.venv/bin/python -m evals.run --url http://localhost:8101 --out docs/results/my-run
.venv/bin/python -m evals.gate --baseline evals/baselines/replay-baseline.json --candidate docs/results/my-run.json
```
Flags: `--concurrency N`, `--max-rpm N` (client-side pacing), `--categories ...`, `--variant baseline|worse`,
`--stream` (time-to-first-token), `--api-key-env NAME` (name of an env var; the key is never printed).

## What CI proves and does not prove
The cassette is **synthetic**: `evals/make_cassettes.py` scripts a reply for each item, wrong at a
seeded rate (baseline 12%, "worse" 45%). So CI shows the **harness** works: requests flow through the
gateway, scorers run, intervals are computed, and the gate fails on a seeded degradation and passes on
an identical run. It says **nothing about any real model**. Real numbers need `docs/RUN-REAL.md`.

## Regression gate
Fails only if all three hold (per scope): drop > `--max-drop` (default 5 points), the paired bootstrap
95% interval of the difference excludes zero, and n >= `--min-n` (default 30). Items are paired by id.
Tests: `tests/test_evals_run.py::test_gate_*`.

## LLM judge: known biases
- **Self-preference**: models rate their own style higher → the judge provider must differ from the
  tested one (enforced by comparing `x-served-by`).
- **Verbosity / position bias**: we grade one answer at a time against a fixed one-word rubric.
- **Unreliable**: measure agreement with the hand-labelled `evals/judge_calibration.jsonl` (accuracy
  and Cohen's kappa) and report it with any judge number. The calibration labels are drafts too.

## Limits (honest)
Small samples (about 40 per category) give wide intervals; label noise is unmeasured; the sets are
short and easy; extraction and instruction checks are strict string rules; no multilingual or
long-context coverage.
