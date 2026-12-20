PROJECT: Self-Healing LLM Gateway (portfolio project, AI-infrastructure internship)
Stack: Python, FastAPI, httpx, redis-py (async), pytest, prometheus-client,
Docker Compose. Frontend: React (Vite) in /frontend, deployed on Vercel.
Providers: Groq, Gemini, and a clearly labelled MOCK provider that can be told to
fail or slow down.

API
- POST /v1/chat/completions (OpenAI-style body)
  requires headers x-tenant, x-feature, x-request-id; else 400 naming the header
  response header x-served-by = provider that answered
- GET /health (liveness), GET /ready (readiness)
- GET /status (JSON: providers, breaker state, cooldown left, last 50 requests)
- POST /chaos/{provider}?mode=fail|slow|ok
  real providers: needs CHAOS_TOKEN. Public UI may only affect the mock.
- GET /metrics (Prometheus)

Behaviour (tunable config defaults, not measured truths)
- Provider order: groq -> gemini -> mock
- Timeouts: connect 2s, read 10s
- Timeout / 5xx: one retry with exponential backoff + jitter, then next provider
- 429: skip provider, respect Retry-After
- 401/403: NO retry, NO silent failover; return a clear error and log it
- Breaker per provider: closed -> open when >=50% of last 10 calls failed
  (min 5 samples); open 30s; then half-open allows 1-3 probe calls;
  success closes, failure reopens
- State in Redis (shared across instances). If Redis is unreachable: short timeout,
  fall back to local in-memory state, log a warning, increment redis_fallback_total,
  retry Redis in the background and switch back when it answers
- All providers down -> clear 503

Public demo safety
- Keys only in server env vars; never in frontend or git
- Public demo traffic goes to MOCK only unless DEMO_USE_REAL_PROVIDERS=true
- Real-provider traffic requires GATEWAY_API_KEY
- Per-IP rate limit (default 30/min) and global daily cap (default 500/day),
  stored in Redis with the same in-memory fallback
- Max input length and a clamp on output tokens
- CORS allowlist from ALLOWED_ORIGINS

Metrics: request latency histogram, error rate, failover count,
breaker state gauge, redis_fallback_total

Frontend (control room, not a chat box): provider cards with breaker state and
cooldown countdown, live request stream showing x-served-by and latency,
chaos buttons (mock only), failover timeline, small latency chart.
Distinctive ops-console look. Polls /status every second.

Also: pytest (breaker and failover unit tests using the mock; integration test
with Redis), Dockerfile + docker-compose (gateway, redis, prometheus, grafana),
GitHub Actions (tests + docker build), shell script (health check, restart
container, rotate logs), README + runbook, deployment notes.

DEFINITION OF DONE
- Break a provider with the chaos switch and watch x-served-by change
- Breaker closes again after recovery, covered by tests
- Kill Redis: service keeps answering and redis_fallback_total rises
- Public demo cannot reach real providers without the gateway key
- One measured failover time, labelled "simulated"

CUT FIRST if time runs short: kind/Kubernetes, then Grafana polish, then load test

---

## DEFINITION OF DONE — status (updated after slice 11)

Done and verified by automated tests (and a local run where noted):
- [x] Break a provider with the chaos switch and watch x-served-by change —
      `test_chaos_moves_traffic_and_breaker_recovers`; also seen live locally with
      `scripts/chaos_demo.sh` (mock providers, simulated).
- [x] Breaker closes again after recovery, covered by tests —
      `test_breaker_opens_skips_then_closes_after_recovery`, `test_chaos_moves_traffic_and_breaker_recovers`.
- [x] Kill Redis: service keeps answering and redis_fallback_total rises —
      `test_kill_redis_keeps_serving_then_switches_back` (real redis-server); also seen live
      locally with a host redis-server. **Not yet checked inside Docker Compose.**
- [x] Public demo cannot reach real providers without the gateway key —
      `test_public_caller_only_reaches_mock`, `test_wrong_key_is_treated_as_public`,
      `test_valid_key_without_flag_is_still_mock_only`. **Not yet checked on a deployed instance.**
- [ ] One measured failover time, labelled "simulated" — the tool exists
      (`scripts/load_test.py`, phase 2) and works; **the owner runs it with `--save`** to record
      the number in `docs/results/load-test-mock.txt`. No number is pre-filled.

Still to do by hand (owner):
- [ ] `docker compose up --build`, then `docker compose stop redis` and watch `redis_up` / `redis_fallback_total` in Prometheus
- [x] Look at the control-room UI in a browser (Phase 9: headless Chromium screenshots, docs/screenshots/)
- [x] `scripts/load_test.py --save` (Phase 9: docs/results/load-test-mock.txt, simulated, mock providers)
- [ ] Push to GitHub and confirm the CI workflow goes green (never run on GitHub yet)
- [ ] Deploy: Upstash → Render → Vercel following `docs/DEPLOY.md`, then `scripts/smoke.sh <render-url>`

Cut (in SPEC order): kind/Kubernetes; Grafana (compose has gateway, Redis and Prometheus only);
load-test history/charts. Also not built: streaming, per-tenant quotas, per-user auth (see README).


---
## Platform build (branch `platform`, Phases 0-7): status
See STATE.md for the precise list. Done: quality baseline, evals + tracing + forensics, reliability + streaming, demo agent + bench + runs UI, cache + routing + offline-trained router, prompt canary + guardrails, experiments + SLO + platform panel, multi-replica check. All measured results are simulated and saved in docs/results/. Unverified: Docker, nginx, Grafana, promtool, real providers, browser rendering.

## Phase 8 (honesty pass on branch `platform`): status
Done and tested: Docker image contents checked without Docker (found and fixed a missing `ml/`); output contracts so HTTP-200 junk fails over as `bad_output` (ADR 0008); 429 behaviour diagnosed (cooldown, not a bug); claims ledger `docs/CLAIMS.md` with a test that its evidence exists; as-deployed security tests built from `render.yaml`, new `PROXY_HOPS`; label review tool `python -m evals.review`; real-provider baseline script (written, never run); walkthrough, five exercises, narrated demo and demo doc.
Definition of done for Phase 8 items = a test or a saved result, as listed in docs/CLAIMS.md. Still NOT done (needs you, a browser, Docker or real keys): human review of the 161 golden labels, viewing the UI in a browser, Docker/compose/nginx/promtool runs, GitHub push and CI, Render/Vercel deploy, any real-provider run, re-measuring the mutation score after the failover change. See STATE.md "Remaining work".

## Phase 9 (verification pass on branch `platform`): status
Ran for the first time: Docker compose stack, Redis outage, two replicas behind nginx, Grafana dashboard queries, promtool, a headless-browser pass over every UI state, a local CI replay (incl. a clean Python 3.13 container), actionlint, and all measurements re-run (experiments, bench, load test, mutation 97.2%). Real bug found by running: SLO ratio rules returned no data without 5xx series (fixed, tested). Details: STATE.md "Phase 9", raw evidence under docs/results/.
Still NOT done (needs you or real accounts): push to GitHub and a green CI run, Render/Vercel deploy, real-provider runs, human review of golden labels.
