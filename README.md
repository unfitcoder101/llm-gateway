# Self-Healing LLM Gateway

**An observability and reliability layer for LLM agents.** It routes and protects LLM calls, traces a
multi-step agent run, finds the **first** step that went wrong, recovers where it can, and turns the
failure into a regression test.

> Everything measured here is **simulated** (mock providers or synthetic cassettes, one local machine).
> Nothing in this repo claims a real model's quality, latency or uptime. Real providers are never
> called by the tests, the benchmarks or the public demo. The mock provider is always labelled `mock`.

## The problem

An agent makes 5-30 dependent LLM calls. One provider outage, a 429 storm, a stream that dies halfway,
or a prompt change that quietly breaks JSON can sink a whole run, and the logs show only a pile of
separate requests. You need to (1) keep calls alive, (2) see the run as one story, (3) know *which
step* failed first and why it probably failed, (4) not repeat the failure.

## What it does

| Area | What exists | Where |
|---|---|---|
| Failover and protection | ordered providers, circuit breaker, retries with backoff, retry budget, hedged backup calls, per-provider concurrency limit with load shedding | `core/failover.py`, `core/breaker.py`, `core/protect.py`, `core/limiter.py` |
| Streaming (SSE) | failover only before the first chunk, explicit interruption event after, client-disconnect cancels the upstream call | `core/streaming.py`, `docs/STREAMING.md` |
| Shared state | Redis with atomic Lua scripts, in-memory fallback if Redis dies | `core/state.py`, `core/atomic.py`, `docs/RELIABILITY-GUARANTEES.md` |
| Budgets, idempotency, coalescing | per-tenant token/USD budgets, `Idempotency-Key`, identical in-flight requests share one call | `core/budget.py`, `core/idempotency.py`, `core/coalesce.py` |
| Tracing and forensics | SQLite traces per request and per **run**, redaction, tenant isolation; first *observed* failure vs *inferred* cause with evidence and confidence | `core/trace.py`, `forensics/` |
| Evals | 161 golden items (labels still draft), deterministic scorers separate from an optional LLM judge, bootstrap and paired statistics, regression gate | `evals/`, `docs/EVALS.md` |
| Demo agent and bench | scripted mock agent, sandboxed tools, 24 tasks, protections ON vs OFF under 6 simulated faults | `agent/`, `bench/`, `docs/BENCH.md` |
| Cache and routing | exact then optional semantic cache, model catalog (prices are config), complexity router, cascade, router trained offline in PyTorch | `core/cache.py`, `core/router.py`, `ml/`, `docs/ROUTING-CACHE.md` |
| Prompts and guardrails | versioned prompts, canary split, automatic rollback by a two-proportion test, input/output guardrails | `core/prompts.py`, `core/guardrails.py` |
| Experiments, SLO | 8 fault experiments with hypotheses and verdicts, burn-rate alerts | `experiments/`, `docs/EXPERIMENTS.md`, `docs/SLO.md` |
| Multi-replica | two real processes on one Redis | `experiments/multi_replica.py`, `docs/MULTI-REPLICA.md` |
| UI | control room, agent-run timeline with flagged first failure and diagnosis, platform panel | `frontend/` |

## Architecture

```mermaid
flowchart LR
    UI["React UI<br/>control room · agent runs · platform"] --> GW
    AG["Agent / curl"] --> GW
    subgraph GW["Gateway (FastAPI)"]
        direction TB
        PRE["Headers · tenant auth · rate limit<br/>size + tools policy"] --> PR["Prompt variant + input guardrail"]
        PR --> CA{"Cache<br/>exact → semantic"}
        CA -- miss --> RT["Router<br/>cheap / strong / cascade"]
        RT --> FO["Failover core<br/>breaker · retries · hedge · limiter"]
        FO --> OG["Output guardrail"]
        OG --> TR[("Trace store<br/>SQLite")]
    end
    FO --> P1["Providers<br/>(real: key + flag only)"]
    FO --> P2["mock providers"]
    FO <--> RD[("Redis<br/>breaker · limits · budgets<br/>falls back to memory")]
    TR --> FX["forensics<br/>first failure · export"]
    FX --> EV["evals/candidates.jsonl<br/>(needs human label)"]
    GW -- /metrics --> PM["Prometheus<br/>SLO burn-rate alerts"]
```

### Request lifecycle
1. Required headers (`x-tenant`, `x-feature`, `x-request-id`; optional `x-run-id`, `x-step`) and tenant identity.
2. Sliding-window rate limit (Redis Lua) → body and tools policy → optional `x-prompt` variant → input guardrail.
3. Idempotency claim → tenant budget reservation → daily cap → provider list (public callers get mocks only).
4. Cache lookup (exact, then semantic if enabled) → router picks tier order (`x-routing-reason`).
5. Failover core: skip open breakers, call with a deadline, retry within the retry budget, hedge slow calls, shed when a provider is full.
6. Output guardrail → settle budget → trace (`x-cost-estimate-usd`, `x-guardrail`, `x-cache`) → metrics.
7. Streaming follows the same path but commits at the first chunk; afterwards a failure becomes a `stream_interrupted` event, never a silent restart.

## Demo scenarios (all local, all simulated)

```bash
# 1. Failover: break mock-a, watch x-served-by move
scripts/chaos_demo.sh

# 2. An agent run that hits a failure: UI → "agent runs" tab → fault: provider_down, protections OFF vs ON
#    (or: curl -XPOST 'localhost:8000/demo/agent-run?task=copy-1&scenario=provider_down&protections=off')

# 3. A bad prompt gets canaried and rolled back: UI → "platform" tab → "run bad-prompt canary"
#    (or: curl -XPOST localhost:8000/demo/canary)

# 4. Turn a failed run into a regression candidate
.venv/bin/python -m forensics find --db traces.db
.venv/bin/python -m forensics export --db traces.db --out evals/candidates.jsonl
```

## Measured results (saved raw in `docs/results/`; simulated)

**Agent bench** (24 tasks x 3 repeats, scripted mock agent, `docs/results/bench-mock-r3-contracts.md`, simulated): pass rate with the gateway protections off vs on.

<!-- bench-table:start -->
| simulated fault | protections off | protections on |
|---|---|---|
| none | 98.6% | 98.6% |
| provider_down | 0.0% | 98.6% |
| flaky_provider | 73.6% | 98.6% |
| provider_slow | 0.0% | 98.6% |
| bad_json | 0.0% | 98.6% |
| mid_stream_break | 0.0% | 98.6% |

*24 tasks x 3 repeats per cell, git `0fc5d23`, label: simulated, mock providers, local machine. Generated by `scripts/build_readme_tables.py` from `docs/results/bench-mock-r3-contracts.json`.*
<!-- bench-table:end -->

"On" includes output-contract validation (ADR 0008): the agent declares `x-expect: json` and the gateway fails over when a provider answers HTTP 200 with junk (`bad_json`). Before contracts existed the same scenario scored 0% vs 0% (`docs/results/bench-mock-r3.md`). The mock agent's own seeded mistakes cap the best case near 99%. This checks the mechanism on a scripted mock; it says nothing about real models, and valid-but-wrong JSON is still invisible to the gateway.
**Eval harness** on a synthetic replay cassette: 88.8% overall (n=161); it proves the harness and the regression gate work, not any model's quality.
**Routing, cache, guardrails, experiments, multi-replica:** `docs/ROUTING-CACHE.md`, `docs/EXPERIMENTS.md`, `docs/results/guardrails-eval.md`, `docs/MULTI-REPLICA.md`. Headlines: no threshold makes the trigram semantic cache safe; even a real embedder reused ~13% of near-miss pairs at 0.9; a 20% retry budget cut retry amplification from 4.0x to about 1.4x (`docs/EXPERIMENTS.md`); checking a canary after every request at alpha 0.05 wrongly rolled back about a quarter of identical variants, so the default alpha is now 0.001.

## Reliability mechanisms
Circuit breaker (ratio over a count window, half-open probes), retries with backoff and jitter, retry budget, hedging with a budget, concurrency limits with shedding, atomic Redis primitives with identical in-memory twins, idempotency keys, request coalescing, tenant budgets in micro-USD, SSE commit-point rule. Tested with unit tests, Hypothesis property tests, a real-socket disconnect test, real-Redis tests and mutation testing (mutmut 94.3%, `docs/results/mutation.md`).

## Security model
- Keys and tokens are read only from environment variables; `.env` is never committed or printed (`scripts/secret_scan.py` runs in CI).
- Public callers reach **mock providers only**, including for streaming. Real providers and `tools` need `Authorization: Bearer GATEWAY_API_KEY` **and** `DEMO_USE_REAL_PROVIDERS=true`.
- Trace, run, rollout and admin endpoints need an admin token or a tenant key; another tenant's data looks like "not found". The public demo exposes only sanitized mock data.
- Size and output-token clamps, per-IP and daily limits, CORS allowlist. Prompts are stored as a hash plus a short redacted snippet unless you opt in.
- The demo agent's file tools are confined to a temp dir and tested against traversal and symlinks, but they are **not a production sandbox**.
- Threat model: `docs/THREAT-MODEL.md`.

## Run locally

Python 3.14 locally (3.13 in Docker/CI); Node 22+.
```bash
uv venv -p 3.14 .venv && uv pip install -p .venv -r requirements-dev.txt
cp -n .env.example .env                   # git-ignored; never printed or committed
redis-server --save "" --appendonly no &  # optional: without it you get the memory fallback
.venv/bin/uvicorn main:create_app --factory --port 8000
cd frontend && npm ci && npm run dev      # http://localhost:5173
```
Optional offline ML tooling (separate environment, not in the Docker image): `uv venv .venv-ml && uv pip install --python .venv-ml/bin/python -r requirements-ml.txt -r requirements.txt`.

## Tests and checks
```bash
.venv/bin/pytest -q                                   # backend (real-Redis tests skip without redis-server)
.venv/bin/ruff check . && .venv/bin/mypy core providers evals forensics agent bench main.py config.py ml
.venv/bin/python scripts/secret_scan.py && .venv/bin/pip-audit -r requirements.txt
cd frontend && npm test && npm run build
```
Reproduce results: `python -m bench.run --repeats 3 ...`, `python -m evals.route_eval --build-data && python -m evals.route_eval`, `python -m evals.semantic_eval --embedder trigram`, `python -m evals.guardrail_eval`, `python -m experiments.run`, `python -m experiments.multi_replica`.

## Known limitations
- Golden-set labels are all `draft` until a human reviews them; the judge is not calibrated against humans beyond a 14-item file.
- Routing and cascade evidence is synthetic (assumed tier accuracies). The API embedder was never exercised (needs a key).
- Output contracts, output guardrails and prompt-rollout outcomes do not apply to streaming (the first byte is already sent). A PII/secret guardrail finding flags or blocks but does not trigger failover; only a broken output *contract* does.
- Cache, coalescing, retry/hedge budgets and rollout statistics are per replica; traces are per process SQLite.
- Mid-stream failures cannot be healed by the gateway (only by the caller retrying).
- Docker, nginx, Grafana and `promtool` were not run; configs are syntax-checked only. The frontend was built and unit-tested, not browser-tested.
- No real-provider run was made (see `docs/RUN-REAL.md` for the commands you would run).

## Future improvements
Human-reviewed golden labels; feeding guardrail/JSON-validation failures into failover; sequential testing for canaries; shared cache; OpenTelemetry export; per-tenant routing policies.

## Learn, demo, verify
- Follow four requests through the code (normal, failover, broken stream, failed agent run): [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md), runnable with `python -m scripts.walkthrough <normal|failover|stream|agent>`.
- Rewrite the core from memory: [exercises/README.md](exercises/README.md) (headers, limiter, breaker, failover loop, first-failure finder; your stub vs tests).
- Narrated, simulated demo: `scripts/demo.sh` and [docs/DEMO.md](docs/DEMO.md) (video script, screenshot do/don't list).
- What is proven and what is not: [docs/CLAIMS.md](docs/CLAIMS.md) (every claim mapped to a test or saved result, or marked UNVERIFIED).
- Review golden labels yourself: `python -m evals.review --reviewer "Your Name"` (`--status` shows progress; nothing is auto-approved).
- Real-provider baseline (you run it, it asks first): `scripts/run_real_baseline.sh`, see [docs/RUN-REAL.md](docs/RUN-REAL.md).

## More
[docs/CONCEPTS.md](docs/CONCEPTS.md) · [docs/CLAIMS.md](docs/CLAIMS.md) · [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md) · [LEARN.md](LEARN.md) · [docs/LEARNING-ROADMAP.md](docs/LEARNING-ROADMAP.md) · [docs/INTERVIEW.md](docs/INTERVIEW.md) · [docs/DEPLOY.md](docs/DEPLOY.md) · [docs/RUNBOOK.md](docs/RUNBOOK.md) · [docs/RUN-REAL.md](docs/RUN-REAL.md) · [STATE.md](STATE.md) · [SPEC.md](SPEC.md)
