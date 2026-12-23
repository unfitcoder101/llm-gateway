# Self-Healing LLM Gateway

**An observability and reliability layer for LLM agents.** It routes and protects LLM calls, traces a
multi-step agent run, finds the **first** step that went wrong, recovers where it can, and turns the
failure into a regression test.

> Most benchmarks and evaluations are **simulated** (mock providers or synthetic cassettes on a local machine). The separately documented [real Groq pilot](docs/results/groq-pilot-2026-12-24/README.md) used 20 opt-in local calls. CI and the public demo never call real models. No production-quality, cost, reliability or uptime claim is made.


## Live demo

[Open the Gateway Control Room](https://llm-gateway-delta-pearl.vercel.app) · [Gateway health](https://llm-gateway-rzzf.onrender.com/health) · [API docs](https://llm-gateway-rzzf.onrender.com/docs)

Deployed on Vercel (React), Render (Docker/FastAPI) and Upstash (Redis). Try a normal mock request, set `mock-a` to FAIL, send again to see failover, then restore OK and wait for the recovery probe. The Agent Runs tab compares protections on/off; Platform includes a simulated prompt canary and saved evaluation results.

On 2026-12-24, all 11 post-deployment checks passed on both the diagnostic and restored main deployments, including streaming, CORS, Redis connectivity, unauthorized access rejection and HTTP 429 after a bounded burst. The exhausted request allowance remained zero for normal, forged single-address and forged two-address forwarded headers. [CI for the verified main commit](https://github.com/unfitcoder101/llm-gateway/actions/runs/51425753631) passed backend, replay eval, frontend and Docker jobs. Live browser checks exercised failover, breaker recovery, a simulated agent outage and prompt rollback. See [deployment evidence](docs/results/live-deployment-2026-12-24.md). The free backend may need time to wake from idle. This is a shared public mock demo: do not submit private prompts or sensitive tenant/feature labels.

<table>
<tr>
<td width="50%"><img src="docs/screenshots/desktop-04-control-breaker-open.png" alt="Control room: mock-a failing on purpose, its breaker open, traffic moved to mock-b"></td>
<td width="50%"><img src="docs/screenshots/desktop-07-runs-failure-with-diagnosis-protections-off.png" alt="Agent run with protections off: first observed failure flagged, inferred cause marked not confirmed"></td>
</tr>
<tr>
<td align="center"><sub>Control room: <code>mock-a</code> is failing on purpose (simulated), its breaker is open, traffic moved to <code>mock-b</code>.</sub></td>
<td align="center"><sub>Agent run, protections off: the first <b>observed</b> failure is flagged; the cause is only <b>inferred</b>, never confirmed.</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/desktop-08-runs-recovered-protections-on.png" alt="Same run with protections on: every step failed over and the task passed"></td>
<td><img src="docs/screenshots/mobile-04-control-breaker-open.png" alt="The same control room on a phone-width screen" width="260"></td>
</tr>
<tr>
<td align="center"><sub>Same run, protections on: each step fails over to <code>mock-agent-b</code> and the task passes.</sub></td>
<td align="center"><sub>Phone width (390 px). More screens: <a href="docs/screenshots/">docs/screenshots</a>.</sub></td>
</tr>
</table>

<sub>Screenshots are real: headless Chromium against a local backend with mock providers only. Every failure shown is simulated.</sub>

## The headline demo: an agent fails, the gateway recovers, the failure becomes a test

`scripts/demo.sh` (offline, mock providers; 19 seconds paced for a screen recording, 2 seconds with `--fast`, timed on the local machine) runs this story. The excerpt below is its real output.

```text
== Act 1: protections OFF. One provider, no retries, no failover.
RESULT protections OFF: FAILED after 2 step(s); verifier says: out1.txt was not created; agent error: gateway failed (503) after 2 tries

== Act 2: protections ON. Same task, same fault.
RESULT protections ON: PASSED after 3 step(s); verifier says: ok

== Act 3: trace timeline
run demo-off: 2 step(s)
  step 1  HTTP 503  served_by=None  mock-agent-a:server_error
  step 2  HTTP 503  served_by=None  mock-agent-a:server_error
run demo-on: 3 step(s)
  step 1  HTTP 200  served_by=mock-agent-b  mock-agent-a:server_error -> mock-agent-a:server_error -> mock-agent-b:ok
  ...

== Act 4: diagnosis
  FIRST OBSERVED FAILURE (fact): step 1 - step 1 returned HTTP 503 (all_providers_down)
  INFERRED (not confirmed, confidence=high): every available provider failed (mock-agent-a) [step 1]

== Act 5: export to the regression dataset
1 failed run(s); 1 new candidate(s) written (status needs_human_label)
  "status": "needs_human_label",  "expected": null
```

The exported candidate has **no expected answer**: a person labels it (`python -m evals.review`) before it can become a test.
The same story in the UI: *agent runs* tab, fault `provider_down`, protections OFF then ON. Other scripts: `scripts/chaos_demo.sh` (failover against a running gateway), `python -m scripts.walkthrough <normal|failover|stream|agent>`.
Recording script and screenshot do/don't list: [docs/DEMO.md](docs/DEMO.md).

## Measured results (saved raw in `docs/results/`; simulated, mock providers, local machine)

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
**Load test** (200 requests per phase, concurrency 10, one process, `docs/results/load-test-mock.txt`):

<!-- load-table:start -->
| phase (mock providers, 1 process) | requests | errors | p50 | p95 |
|---|---|---|---|---|
| healthy | 200 | 0 | 55.5 ms | 61.2 ms |
| mock-a failing, breaker open | 200 | 0 | 56.5 ms | 65.8 ms |

One request timed alone while mock-a had just started failing: HTTP 200, served by mock-b, 1 failover, 389.8 ms (includes retry backoff; a single sample that varies run to run).

*git `1f9f0c5`, simulated, mock providers, local machine. Generated from `docs/results/load-test-mock.txt`. Mock latency is a configured delay, so these say nothing about real providers.*
<!-- load-table:end -->

**Docker, measured** (mock providers, `docs/results/docker/`): the stack (gateway, Redis, Prometheus) came up healthy and `scripts/smoke.sh` and `scripts/chaos_demo.sh` passed against it. With the Redis container stopped, 10 of 10 requests still returned 200 while `redis_up` went 1 to 0 and `redis_fallback_total` rose from 0 to 84 (both read from the Prometheus HTTP API); after Redis returned, `redis_up` was 1 again (`redis-outage.txt`). All three Prometheus rule groups loaded healthy and `promtool check rules` passes. With two gateway replicas behind nginx on one Redis, a breaker opened by traffic sent only to replica A made replica B skip that provider without ever calling it (`multi-replica-compose.txt`); Grafana's provisioned dashboard answered all 6 panel queries through its own API (`grafana.txt`). Container memory use is in `memory-usage*.txt`.

**Mutation testing** of the breaker, limiter and failover loop: 381 of 392 mutants killed (97.2%), the 11 survivors listed by hand (`docs/results/mutation.md`).

**Eval harness** on a synthetic replay cassette: 88.8% overall (n=161); it proves the harness and the regression gate work, not any model's quality.
**Routing, cache, guardrails, experiments, multi-replica:** `docs/ROUTING-CACHE.md`, `docs/EXPERIMENTS.md`, `docs/results/guardrails-eval.md`, `docs/MULTI-REPLICA.md`. Headlines: no threshold makes the trigram semantic cache safe; even a real embedder reused ~13% of near-miss pairs at 0.9; a 20% retry budget cut retry amplification from 4.0x to about 1.4x (`docs/EXPERIMENTS.md`); checking a canary after every request at alpha 0.05 wrongly rolled back about a quarter of identical variants, so the default alpha is now 0.001.

## Reliability mechanisms
Circuit breaker (ratio over a count window, half-open probes), retries with backoff and jitter, retry budget, hedging with a budget, concurrency limits with shedding, atomic Redis primitives with identical in-memory twins, idempotency keys, request coalescing, tenant budgets in micro-USD, SSE commit-point rule. Tested with unit tests, Hypothesis property tests, a real-socket disconnect test, real-Redis tests and mutation testing (mutmut 97.2% on the breaker, limiter and failover loop, `docs/results/mutation.md`).

## Security model
- Keys and tokens are read only from environment variables; `.env` is never committed or printed (`scripts/secret_scan.py` runs in CI).
- Public callers reach **mock providers only**, including for streaming. Real providers and `tools` need `Authorization: Bearer GATEWAY_API_KEY` **and** `DEMO_USE_REAL_PROVIDERS=true`.
- Trace, run, rollout and admin endpoints need an admin token or a tenant key; another tenant's data looks like "not found". The public demo exposes only sanitized mock data.
- Size and output-token clamps, per-IP and daily limits, CORS allowlist. Prompts are stored as a hash plus a short redacted snippet unless you opt in.
- The demo agent's file tools are confined to a temp dir and tested against traversal and symlinks, but they are **not a production sandbox**.
- Threat model: `docs/THREAT-MODEL.md`.

## Real-provider pilot (local, not production)

On 2026-12-24, the owner ran 20 real GPT-OSS 20B requests through the local gateway on Groq (5 requests/minute, 1 concurrent, no retries or alternate providers): **20/20 HTTP 200**, **20/20 deterministic scorer passes**, p50/p95 **476.4/864.7 ms**. Provider usage was 2,074 input and 1,485 completion tokens; the paid-rate reference estimate was $0.00088718, not a charge. Only 1 of 20 labels was human-reviewed; the sample was a non-random prefix with narrow tasks. The [evaluation report, saved responses and dataset snapshot](docs/results/groq-pilot-2026-12-24/README.md) document limits and reproducibility. Scores were reproduced offline from the uploaded files. This result does not measure real failover, production latency, or general model accuracy.

## Known limitations
- **Still unverified:** broad real-provider quality, real failover, streaming TTFT, production real-provider latency, actual billed cost, sustained live load and uptime. The public mock deployment, bounded checks and controlled forwarded-header tests are documented above. Proxy topology can change and must be re-verified. Free-tier resources and ephemeral trace storage limit the demo.
- Browser checks used headless Chromium only (two widths); other browsers and real devices were not tried. Grafana was queried through its API, not looked at by a person.
- Golden-set labels remain `draft` until a human reviews them (`python -m evals.review`); only 1/20 labels in the real pilot was human-reviewed. The judge is not calibrated against humans beyond a 14-item file.
- Routing and cascade evidence is synthetic (assumed tier accuracies). The API embedder was never exercised (needs a key).
- Output contracts, output guardrails and prompt-rollout outcomes do not apply to streaming (the first byte is already sent). A PII/secret guardrail finding flags or blocks but does not trigger failover; only a broken output *contract* does. Valid-but-wrong JSON is invisible to the gateway.
- Cache, coalescing, retry/hedge budgets and rollout statistics are per replica; traces are per process SQLite.
- Mid-stream failures cannot be healed by the gateway (only by the caller retrying).
- Mock latency is a configured delay: the load-test numbers measure this process and the mocks, not a provider. The 98.6% ceiling in the bench is the scripted mock agent's own seeded mistakes.
- Mutation testing leaves 11 survivors (documented); coverage is 93% (92.96% at the last run) with the PyTorch parity test skipped outside `.venv-ml`.
- The bounded [real-provider pilot](docs/results/groq-pilot-2026-12-24/README.md) is the only recorded real inference run. It is not a quality benchmark. See [docs/RUN-REAL.md](docs/RUN-REAL.md) for the opt-in runner.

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
scripts/predeploy_check.sh                            # static deploy checks + the commands above (docs/DEPLOY.md)
```
Reproduce results: `python -m bench.run --repeats 3 ...`, `python -m evals.route_eval --build-data && python -m evals.route_eval`, `python -m evals.semantic_eval --embedder trigram`, `python -m evals.guardrail_eval`, `python -m experiments.run`, `python -m experiments.multi_replica`.

## Future improvements
Human-reviewed golden labels; feeding guardrail/JSON-validation failures into failover; sequential testing for canaries; shared cache; OpenTelemetry export; per-tenant routing policies.

## Learn, demo, verify
- Follow four requests through the code (normal, failover, broken stream, failed agent run): [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md), runnable with `python -m scripts.walkthrough <normal|failover|stream|agent>`.
- Rewrite the core from memory: [exercises/README.md](exercises/README.md) (headers, limiter, breaker, failover loop, first-failure finder; your stub vs tests).
- Narrated, simulated demo: `scripts/demo.sh` and [docs/DEMO.md](docs/DEMO.md) (video script, screenshot do/don't list).
- What is proven and what is not: [docs/CLAIMS.md](docs/CLAIMS.md) (every claim mapped to a test or saved result, or marked UNVERIFIED).
- Review golden labels yourself: `python -m evals.review --reviewer "Your Name"` (`--status` shows progress; nothing is auto-approved).
- Real-provider pilot (plan only by default; `--run` requests confirmation): `python -m evals.groq_baseline`, see [docs/RUN-REAL.md](docs/RUN-REAL.md).

## More
[docs/CONCEPTS.md](docs/CONCEPTS.md) · [docs/CLAIMS.md](docs/CLAIMS.md) · [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md) · [LEARN.md](LEARN.md) · [docs/LEARNING-ROADMAP.md](docs/LEARNING-ROADMAP.md) · [docs/INTERVIEW.md](docs/INTERVIEW.md) · [docs/DEPLOY.md](docs/DEPLOY.md) · [docs/RUNBOOK.md](docs/RUNBOOK.md) · [docs/RUN-REAL.md](docs/RUN-REAL.md) · [STATE.md](STATE.md) · [SPEC.md](SPEC.md)
