# STATE (read me first if you are continuing this work without the chat)

Branch: `platform` (never push; never deploy; never read `.env`; never call real providers).
Python: `.venv` (uv, Python 3.14). Run tests: `.venv/bin/python -m pytest -q`. Lint: `.venv/bin/ruff check .`
Types: `.venv/bin/mypy core providers evals forensics agent bench main.py config.py`.

## Phase status
| Phase | Status |
|---|---|
| 0 Quality baseline | DONE: ruff, mypy, coverage gate 90, pip-audit, secret scan, ADRs 0001-0006, THREAT-MODEL |
| 1 Evals + tracing + forensics | DONE (see below for gaps) |
| 2 Reliability + streaming | DONE: Lua limiter, budgets, idempotency, coalescing, shedding, retry budget, hedging, SSE, mutmut 94.3% (see docs/results/mutation.md) |
| 3 Agent + bench + run UI | DONE: agent/, bench/ (24 tasks, 6 scenarios x ON/OFF), run-forensics, /demo/agent-run + frontend Runs tab (built + vitest only, NOT visually checked in a browser) |
| 4 Cache + routing | DONE: core/cache.py, embed.py (trigram, API, local ST), catalog.py, router.py (modes + cascade), ml/ (PyTorch in .venv-ml, JSON weights, pure-Python inference), results in docs/results/{semantic-sweep-*,routing-synthetic}. NOT done: API embedder never exercised (needs a key); cache/router metrics not on the frontend; ML router not wired into the bench |
| 5 Prompts/canary/guardrails | DONE: core/prompts.py, core/guardrails.py, GET/POST /rollouts (admin), POST /demo/canary, /public/canary, x-guardrail + x-prompt-version headers, evals/guardrail_eval.py (58 prompts). NOT done: output guard does not apply to streams; a guardrail finding does not trigger failover/retry (so bench bad_json is still unhealed); rollout stats are per-replica memory; frontend has no canary panel yet (Phase 6 Platform panel) |
| 6 Experiments/SLO/dashboard | not started |
| 7 Multi-replica | not started |

## Phase 1 known gaps
- `evals/run.py --stream` needs the SSE endpoint from Phase 2 (untested until then).
- `docs/RUN-REAL.md` mentions cassette recording by hand; a `--record` flag is not implemented.
- Golden labels are all `draft` (assistant-written, no human review).
- Frontend does not show runs yet (Phase 3).
