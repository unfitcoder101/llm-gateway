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
