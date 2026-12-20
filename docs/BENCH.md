# Mini benchmark: a multi-step agent under simulated faults

**Everything here is simulated**: the "model" is a scripted mock policy (`providers/mock_agent.py`), the
faults are the mock chaos switch, the gateway runs in-process on a laptop. It tests the plumbing
(failover, breaker, retries, hedging, tracing, forensics), not any real model.

## Pieces
- `agent/tools.py` - `read_file`, `write_file`, `list_dir` confined to a temp dir. **Not a production sandbox** (see its docstring and `tests/test_agent_tools.py`: `../`, absolute paths, NUL bytes, symlinks that leave the root, dangling symlinks, symlinked directories).
- `agent/loop.py` - ~140-line loop. Talks only to the gateway (`x-run-id`, `x-step`). Reports tool errors, unparseable replies and giving up to `POST /runs/{id}/events`.
- `bench/tasks.py` - 24 tasks (12 kinds x 2) with deterministic verifiers. The expected output is recomputed from the original inputs inside the verifier; it is never in the workspace, a tool result or a prompt (`tests/test_bench.py`).
- `providers/mock_agent.py` - scripted policy with seeded mistakes: invalid JSON, a typo'd path, an invented tool, a silently wrong answer.
- `bench/run.py` - tasks x scenarios x protections ON/OFF x repeats, paired statistics, forensics on every failed run.

## Scenarios
| scenario | what is injected |
|---|---|
| none | only the policy's own mistakes |
| provider_down | primary provider returns 503 on every call |
| flaky_provider | primary fails every 3rd call |
| provider_slow | primary sleeps longer than the call deadline |
| bad_json | primary returns HTTP 200 with junk text (the gateway cannot see it) |
| mid_stream_break | primary breaks after 2 streamed chunks (agent streams) |

Protections OFF = one provider, no retries, breaker can never open, no hedging.
Protections ON = two providers, retry + backoff, breaker, retry budget, hedging.

## Run
```bash
.venv/bin/python -m bench.run --repeats 3 --out docs/results/bench-mock-r3 --export-candidates evals/candidates.jsonl
```
Saved result: `docs/results/bench-mock-r3.md (before contracts) and `docs/results/bench-mock-r3-contracts.md` (current)` (summary) and `.json` (every raw run, with its diagnosis).

## How to read the result (and what it does NOT say)
- ON vs OFF is compared on the same (task, repeat) pairs with a paired bootstrap interval and McNemar's exact test.
- The big differences (provider down / slow / mid-stream break) are the *expected* mechanical effect of having a second provider, not a surprise.
- `bad_json`: in the first run (`bench-mock-r3`, before output contracts) the gateway showed **no** improvement (0% vs 0%) because junk arrives as HTTP 200. After ADR 0008 the agent declares `x-expect: json` and the gateway validates and fails over: `docs/results/bench-mock-r3-contracts.md` shows 0% (protections off, no validation) vs 98.6% (on). Both files are kept. This is a mechanism check on a scripted mock, not a claim about real models.
- A side effect that mattered: with contracts on, the policy's *own* seeded invalid-JSON mistakes (same junk from both providers) became 502s and the pass rate in the no-fault scenario dropped to 87.5% until the agent learned to treat an all-invalid 502 as a bad output and ask again (see git history of agent/loop.py).
- `mid_stream_break` recovers only because the agent retries and the breaker eventually opens; the broken stream itself is never failed over (`docs/STREAMING.md`).
- Costs are 0 (mocks). Token counts are `chars/4` estimates.

## Forensics on the failed runs
`python -m forensics find --db <traces.db>` prints, per failed run, the first OBSERVED failure (fact) and the
INFERRED causes (hypothesis, confidence, evidence). The bench saves the diagnosis of each failed run in the JSON and
exports one candidate per (failure group, prompt) to `evals/candidates.jsonl` with status `needs_human_label`.
Promote one with `python -m forensics promote --id cand-... --category factual_qa --scorer '{...}' --expected ...`.
