# STATE (read me first if you are continuing this work without the chat)

Branch: `deploy-prep` (from `main`; never push or deploy from here without being asked; never read `.env`; never call real providers; do not start Docker for this branch's work).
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
| 6 Experiments/SLO/dashboard | DONE: experiments/run.py (8 experiments, 7 matched, `429_storm` did NOT match and is kept), docs/EXPERIMENTS.md, docs/SLO.md + ops/slo-rules.yml (promtool check rules passes, run in Docker in Phase 9), frontend Platform tab fed by frontend/public/platform-summary.json (scripts/build_platform_summary.py). UI screenshot-checked in headless Chromium in Phase 9 (docs/screenshots/) |
| 7 Multi-replica | DONE: experiments/multi_replica.py (2 uvicorn + 1 redis-server, 5/5 checks), tests/test_multi_replica.py, docs/MULTI-REPLICA.md, ops/nginx.conf, Grafana provisioning, compose profiles `replicas` and `grafana` (run in Docker in Phase 9, see the Phase 9 section) |

## Phase 1 known gaps
- `evals/run.py --stream` needs the SSE endpoint from Phase 2 (untested until then).
- `docs/RUN-REAL.md` mentions cassette recording by hand; a `--record` flag is not implemented.
- Golden labels are all `draft` (assistant-written, no human review).
- (Resolved in Phase 3: the frontend now has an agent-runs tab.)

## Remaining work (precise)
1. Human-review golden labels (`evals/datasets/*.jsonl`, all `draft`) and `evals/candidates.jsonl` (81 `needs_human_label`).
2. (Done in Phase 9 with headless Chromium; looking at it yourself in a real browser is still worth 5 minutes.)
3. (Done in Phase 9: promtool, nginx -t, compose config and the full stack ran in Docker.)
4. Real-provider runs: docs/RUN-REAL.md (never run here). Exercise `ApiEmbedder`.
5. (Done in Phase 8 for JSON contracts; still open: apply guardrails and contracts to streams, which is impossible before the first byte.)
6. Shared (Redis) cache and rollout stats; sequential canary test.
7. CI: the header comment in .github/workflows/ci.yml still mentions old wording; add `ml` tests only run locally (`.venv-ml`, torch parity test skips without torch).

## Known failures / caveats
- Experiment `429_storm`: the first hypothesis was wrong and was rewritten after diagnosis; all 8 experiments now "matched" (docs/EXPERIMENTS.md).
- Bench `bad_json`: 0% without protections, 98.6% with output contracts (bench-mock-r3-contracts); old bench-mock-r3 (0/0) is kept.
- Mutation score re-measured in Phase 9: 97.2% (381/392), 11 survivors documented (docs/results/mutation.md).
- bench-mock-r3 meta git_sha is `fb39dfc+dirty` (run before commit).
- Cascade escalated 0 times in the routing eval (wrong answers were fluent).

## Verification commands (last run in Phase 9, all green; raw output in docs/results/final-verification.txt)
`ruff check .`; `mypy core providers evals forensics agent bench main.py config.py ml` (66 files); `pytest -q --cov --cov-fail-under=90` (464 passed, 1 skipped = torch parity test outside .venv-ml; coverage 93.87%); `python scripts/secret_scan.py` (0); `pip-audit -r requirements.txt` (none); `cd frontend && npm test && npm run build && npm audit` (25 tests, 0 vulns).

## Phase 8 progress
- [x] 1 Docker image completeness (checked without Docker): found `ml/` was missing from the image (app would crash at import) and the default trace path unwritable for the non-root user. Fixed Dockerfile (`ml/`, `/data`, `TRACE_DB`), TraceStore falls back to memory loudly. Guards: tests/test_image_contents.py, scripts/check_image_contents.sh (fresh Python 3.13 venv + smoke.sh passed). Docker itself still never run.
- [x] 2 Self-healing for bad outputs: core/contract.py, bad_output attempt kind, failover validator, ADR 0008 (default: does NOT trip the breaker, with a test showing why), 502 `bad_output` when all invalid, `x-contract: unvalidated-stream`. Bench rerun saved: docs/results/bench-mock-r3-contracts.{md,json} (bad_json 0% -> 98.6%, simulated). Honest note: contracts initially lowered the no-fault pass rate to 87.5% (agent fixed). Not done: no real-provider check; `response_format` is not forwarded to real providers.
- [x] 3 429_storm diagnosed: wrong hypothesis, NOT a bug (429 -> cooldown, returns before the breaker). Evidence in docs/EXPERIMENTS.md + tests/test_429_cooldown.py; experiment rewritten (new "matched" is for a hypothesis written after seeing the first result); docs/EXPERIMENTS.md is now generated by scripts/build_experiments_doc.py.
- [x] 4 Claims ledger: docs/CLAIMS.md (R/M/I/C tables; status TEST/RESULT/CODE/UNVERIFIED) + tests/test_claims.py (every cited test and file must exist). README bench table regenerated from bench-mock-r3-contracts; stale claims fixed (INTERVIEW Q8, roadmap pointers, bad_json). Known stale evidence: mutation score (R46) predates the failover change; ledger says so.
- [x] 5 As-deployed security: tests/test_as_deployed.py (env built from render.yaml, fake secrets, .env never read, real providers patched to fail). Route inventory test (no eval/admin HTTP surface; evals are CLI only). Found and fixed a risk: `X-Forwarded-For` first entry is forgeable if the proxy appends -> new `PROXY_HOPS` setting (default 0 = old behaviour; verification curl in DEPLOY section 6). render.yaml/DEPLOY.md/vercel.json updated. NOT verified: what Render's proxy actually does with X-Forwarded-For; nothing deployed.
- [x] 6 Label review tool: `python -m evals.review --reviewer "Name" [--category C]` and `--status`; accept/edit/reject(with reason)/skip/quit, exact single-letter input only, EOF approves nothing, atomic rewrites, rejected items excluded by load_items, eval reports show "human-reviewed labels: X of N (P%)". tests/test_review.py (11). NOT done: the labels themselves (0 of 161 reviewed; that is your job).
- [x] 7 Real-run script (written, NOT run): scripts/run_real_baseline.sh (LIMIT/RPM env; prints plan via `python -m evals.real_plan`, needs you to type the request count, throttled, concurrency 1, random gateway key for this run, keys loaded only by the app, saves under docs/results/real/<timestamp>/, never commits). tests/test_real_plan.py checks the plan, that the script never touches .env, and that a wrong confirmation aborts. Cost figures are estimates from placeholder catalog prices.
- [x] 8 Learning assets: docs/WALKTHROUGH.md (4 scenes, each with code path, predict-then-run) + scripts/walkthrough.py (in-process, mock, deterministic) + tests/test_walkthrough.py (files/symbols exist, scene outputs match the text). exercises/ (5 exercises: SPEC.md, empty stub my_*.py, test file; `EXERCISES_USE_REFERENCE=1` points tests at core/). tests/test_exercises.py proves each passes against the reference and fails (not errors) against the untouched stub. Found+fixed a real bug on the way: window_decide(limit=0) IndexError. LEARN.md Phase 8 entry appended.
- [x] 9 Demo kit: scripts/demo.sh (5 narrated acts, --fast, temp dir only, shows $WORK not real paths) + scripts/demo_run.py + docs/DEMO.md (90 s script, screenshot do/don't checklist). tests/test_demo_kit.py runs it end to end. bench.make_app gained an optional trace_db argument. Not done: nobody has recorded the video or viewed the UI in a browser.
- [x] 10 Final verification (this commit): ruff clean; mypy clean (66 files); pytest 453 passed, 1 skipped (the PyTorch parity test, needs .venv-ml); coverage 94% (docs/results/coverage.md refreshed); frontend 23 tests pass and build OK; secret scan 0 findings; pip-audit clean; tests/test_documented_commands.py checks README/docs commands (modules, scripts, flags) exist.

## Phase 9 (verify what was never run): status
Code measured at `2445a78`; everything after it is results, docs, tests and the mutmut config (check: `git diff 2445a78 HEAD -- '*.py'` lists only tests and scripts/build_readme_tables.py and the load-test `--save` fix, no gateway code).
**Verified by running it (raw evidence in docs/results/):**
- Docker compose (gateway, Redis, Prometheus; mocks only via `ops/compose.mocks-only.yml`): healthy, smoke.sh and chaos_demo.sh pass, Redis stopped -> 10/10 requests still 200, `redis_up` 1->0->1, `redis_fallback_total` rose (docs/results/docker/). Prometheus loads all rule groups; found and fixed a real bug (SLO ratios returned "no data" with no 5xx series).
- Two replicas behind nginx on one Redis: a breaker opened via replica A was respected by replica B. Grafana 11.2 provisioned dashboard: all 6 panel queries answered by its API. Memory caps on every container.
- UI: 36 screenshots (17 states x desktop and mobile) in docs/screenshots/, 0 uncaught page errors; fixed layout, contrast, bar colour, rounding and mobile problems.
- CI: every ci.yml step run locally (Python 3.14) and the backend job replayed in a clean python:3.13-slim container; actionlint clean; fixed missing pyyaml in requirements-dev and hard-coded `.venv` paths.
- Measurements re-run: experiments (8/8 matched), agent bench, load test (`--save` crash fixed), mutation (97.2%).
**Still NOT verified:** GitHub Actions on GitHub (never pushed; `origin` points at a repo that did not exist), Render/Vercel deploy, any real provider, human review of the 161 golden labels, browsers other than headless Chromium, the torch parity test in the normal venv, Grafana looked at by a person.
**Docker cleanup:** compose torn down (`docker compose down`); no `llmgw` containers remain. Other containers on the machine belong to another project and were not touched.

## Deploy prep (branch `deploy-prep`, aimed at the first Upstash + Render + Vercel deploy)
**Done and tested (fakes, a local mock gateway, a local redis-server; raw output in docs/results/deploy-prep-verification.txt):**
- Upstash audit: every Redis command and Lua script listed with the Upstash page that documents it (docs/DEPLOY.md). All supported on paper; `MGET` billing over TCP not confirmed. Rejected `EXPIRE NX`/`EVAL` -> plain-command alternative (`core/compat.py`, not atomic) with a `REDIS FEATURE UNSUPPORTED` log and `redis_unsupported_total` / `redis_compat_ops_total`. Other error replies -> `REDIS COMMAND REJECTED` log + `redis_command_errors_total`, served from memory, backend stays `redis` (no flapping). Before: any error reply logged "UNREACHABLE" and flipped to memory.
- `REDIS_CONNECT_TIMEOUT_S` (default 5.0) separate from `REDIS_TIMEOUT_S` (default now 1.0, was 0.25); the first call and every reconnect ping get the connect allowance; startup `warm_up()` opens the connection. `rediss://` verified to select redis-py's TLS class (no real handshake).
- `/status` is 4 Redis commands for any provider count (was 3 x providers + 2). A plain chat request is 9 commands (13 billed). Pinned by tests/test_redis_load.py.
- Frontend: `VITE_POLL_MS` (default 5000, min 1000), polling pauses while the tab is hidden (frontend/src/lib/poller.js, 6 new vitest tests).
- `scripts/postdeploy_check.sh <gw> <ui> [--skip-burst]` (PASS/FAIL table, exit 1 on FAIL, no credentials sent; the rate-limit check sends limit+1 chat requests, announced at the top and runs last) and `scripts/predeploy_check.sh [--quick]` (+ scripts/predeploy_checks.py). docs/DEPLOY.md has the audit, command counts and a troubleshooting table.
- `.coverage` is no longer tracked.
**Not done / unverified:** nothing was run against a real Upstash, Render or Vercel; what Upstash does after the free 500K commands, its free connection limit, and whether TCP `MGET` bills as one command are unknown; Render's idle time and `X-Forwarded-For` shape are unconfirmed (PROXY_HOPS stays 0 until you run the DEPLOY.md section 6 check); stale-connection behaviour after a Render sleep (redis-py has no retries here) is untested; mutation testing was not re-run (the changed code is core/state.py, outside the mutated core).
**Next, in order:** `scripts/predeploy_check.sh`; push the branch (you); Upstash -> Render -> Vercel as in docs/DEPLOY.md; then `scripts/postdeploy_check.sh $GW $UI`.

## Live deployment update (2026-12-24 IST)
- Public control room: https://llm-gateway-delta-pearl.vercel.app. Gateway: https://llm-gateway-rzzf.onrender.com. Shared state reported Redis.
- Main at `4719ba7`: owner ran predeploy, 494 passed, 1 skipped, 92.96% core coverage. Browser mock requests, failover, circuit breaker opening and recovery, agent protections on/off, and canary rollback worked.
- Diagnostic branch `diagnose-render-proxy` at `336505b`: 497 passed, 1 skipped, 92.98% core coverage. Five redacted observations showed the client was third from right; `PROXY_HOPS=3` on Render, postdeploy 11 passed, 0 failed, 0 skipped. See `docs/results/live-deployment-2026-12-24.md`.
- Restored main (`2f2da46`): 11 postdeploy checks passed, no skips; HTTP 429 on burst request 27, Retry-After 48s. Normal, forged single-address and forged two-address status requests immediately afterwards all reported rate_limit_left=0. The temporary diagnostic URL returned Not Found; control room showed LINK LIVE, STATE REDIS, mock-only, both breakers closed. GitHub push CI completed successfully for `2f2da46` (run 51425753631; backend, evals-replay, frontend, Docker all green).
- Deployment phase complete. Keep mock-only public demo, confirm temporary ADMIN_TOKEN is removed from Render settings (the dashboard value was not inspected), and recheck proxy topology after infrastructure changes. Next phase: bounded real-provider evaluation with explicit spending approval. No real provider traffic or paid infrastructure was used.

## Real-provider pilot update (2026-12-24 IST)
- The owner ran `python -m evals.groq_baseline --run` locally at `33ac07e+dirty`, explicitly confirming 20 calls. Free-plan screenshot confirmed; billed cost was not measured. The public service remains mock-only.
- [Real pilot evidence](docs/results/groq-pilot-2026-12-24/README.md): Groq GPT-OSS 20B, 20/20 HTTP 200 and deterministic passes, p50/p95 476.4/864.7 ms, input/output tokens 2,074/1,485. All scores independently reproduced offline from saved artifacts; 1/20 labels human-reviewed, 19 drafts. No real failover or production latency/uptime conclusion.
- GitHub Actions completed successfully for `33ac07e` ([run 51442747000](https://github.com/unfitcoder101/llm-gateway/actions/runs/51442747000)). Historical branch notes above describe the state at their original phase; this update supersedes earlier no-real-run claims.
- Next: review labels before broad quality claims, expand beyond a narrow prefix, then run an explicitly authorized comparison only if needed. Preserve quota.
