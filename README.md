# Self-Healing LLM Gateway

An OpenAI-style HTTP gateway that sends each chat request to Groq, then Gemini, then two
clearly labelled **mock** providers, and moves traffic away from a provider when it fails.
Each provider has a circuit breaker; shared state lives in Redis and falls back to memory if
Redis disappears. A control-room web UI lets anyone break the **mock** providers on purpose
(simulated chaos) and watch failover happen live.

## Architecture

```mermaid
flowchart LR
    UI["Control room UI<br/>(React, Vercel)"] -- "public headers, polls /status every 2s" --> GW
    CLI["curl / scripts"] --> GW
    subgraph GW["Gateway (FastAPI)"]
        direction TB
        S["Safety<br/>headers, rate limit, daily cap,<br/>size clamps, key check"] --> F["Failover loop<br/>core/failover.py"]
        F <--> H["Health gate<br/>breaker + 429 cooldown<br/>core/breaker.py, core/health.py"]
        F --> C["Chaos wrapper<br/>(simulated fail/slow)"]
    end
    C --> G["Groq (real)"]
    C --> M["Gemini (real)"]
    C --> A["mock-a (MOCK)"]
    C --> B["mock-b (MOCK)"]
    H <--> R[("Redis<br/>breakers, cooldowns,<br/>chaos, counters")]
    R -.->|"if unreachable: in-memory fallback"| H
    P["Prometheus"] -- "scrapes /metrics" --> GW
```

Real providers are only reachable with the gateway key **and** `DEMO_USE_REAL_PROVIDERS=true`;
public traffic only ever reaches the mocks.

## How a request flows

1. `POST /v1/chat/completions` must carry `x-tenant`, `x-feature`, `x-request-id`
   (else 400 naming the missing header — `core/headers.py`).
2. Per-IP rate limit (default 30/min) → 429 with `Retry-After`.
3. Body checks: at most 50 messages and `MAX_INPUT_CHARS` of text (else 413); only
   `messages, temperature, top_p, stop` are forwarded and `max_tokens` is clamped to `MAX_OUTPUT_TOKENS`.
4. Global daily cap (default 500/day) → 429 `daily_cap_reached`.
5. Pick providers: everything if the caller sent `Authorization: Bearer <GATEWAY_API_KEY>` and
   real providers are enabled; otherwise mocks only.
6. Failover loop (`core/failover.py`), in order, for each provider:
   - skip it if its breaker is open or it is cooling down after a 429;
   - call it (hard deadline = connect + read timeout);
   - **ok** → answer, with `x-served-by: <provider>`; provider `reasoning` text is stripped;
   - **timeout / 5xx** → one retry with exponential backoff + jitter, then next provider;
   - **429** → no retry, skip it until `Retry-After` passes;
   - **401 / 403** → stop: 502 `provider_auth_error`, logged. No silent failover — a broken key
     must be noticed, not hidden;
   - every result feeds the breaker (`core/breaker.py`): ≥ 5 results in the last 10 and ≥ 50 %
     failed → open for 30 s → half-open lets up to 3 probes through → first success closes it.
7. Nobody answered → 503 `all_providers_down` listing every attempt.
8. Metrics and the last-50 request log (`/status`) are updated.

## Safety model (public demo)

- Provider keys, `GATEWAY_API_KEY` and `CHAOS_TOKEN` live only in server environment variables.
  The frontend bundle contains none of them; it sends public headers only.
- Public chat traffic → mocks only. Real providers need the Bearer key **and** the server flag.
- Public chaos → mocks only. Chaos on a real provider needs `x-chaos-token`, and that header is
  not allowed by CORS, so a web page can't send it.
- Per-IP rate limit, global daily cap, input size limit, output token clamp, CORS allowlist.
- Counters and breaker state live in Redis; if Redis is down the limits still apply per instance.

## Run locally

Python 3.14 locally (3.13 in Docker/CI); Node 22+.

```bash
uv venv -p 3.14 .venv && uv pip install -p .venv -r requirements-dev.txt
cp -n .env.example .env         # only if you have no .env yet (-n never overwrites); git-ignored

# gateway (tab 1). Without Redis running you'll see a REDIS UNREACHABLE warning: that's the fallback.
redis-server --save "" --appendonly no &          # optional
.venv/bin/uvicorn main:create_app --factory --port 8000

# frontend (tab 2)
cd frontend && npm ci && cp -n .env.example .env && npm run dev   # http://localhost:5173

# scripts (tab 3)
scripts/smoke.sh                    # health, ready, one request, metrics
scripts/chaos_demo.sh               # break mock-a, watch x-served-by move (simulated)
```

Docker Compose (gateway + Redis + Prometheus, memory-capped):

```bash
docker compose up --build           # gateway :8000, Prometheus :9090
docker compose stop redis           # watch redis_up go to 0, requests still answered
```

## Tests

```bash
.venv/bin/pytest -q                 # backend; 2 real-Redis tests skip if redis-server is missing
cd frontend && npm test && npm run build
```
CI (`.github/workflows/ci.yml`) runs the same on every push, plus `docker compose config --quiet`
and a gateway image build. No secrets needed.

## Real-provider testing

Set `DEMO_USE_REAL_PROVIDERS=true` and your keys in `.env`, restart the gateway, then send the
gateway key without ever printing it:

```bash
curl -si localhost:8000/v1/chat/completions -H 'content-type: application/json' \
  -H 'x-tenant: me' -H 'x-feature: try' -H 'x-request-id: real-1' \
  -H "Authorization: Bearer $(grep '^GATEWAY_API_KEY=' .env | cut -d= -f2-)" \
  -d '{"messages":[{"role":"user","content":"Say hi in 5 words"}]}' | grep -iE '^HTTP|x-served-by'
```
Without the header the same request is answered by `mock-a`.

## Performance

No performance numbers are claimed here. To measure on your machine (results are simulated —
mock providers, local machine):

```bash
PROVIDER_ORDER=mock-a,mock-b RATE_LIMIT_PER_MIN=100000 DAILY_CAP=100000 \
  .venv/bin/uvicorn main:create_app --factory --port 8000
.venv/bin/python scripts/load_test.py -n 200 -c 10 --save   # writes docs/load-test-last-run.txt
```
It reports p50/p95, error rate and one measured failover time from that run only.

## What this does NOT do yet

- **Auth is one shared key.** No users, no per-tenant keys, no key rotation. `x-tenant` is just a label.
- **No streaming.** `stream: true` is dropped; replies come back in one piece.
- **No per-tenant quotas.** Limits are per IP and global, not per tenant or per feature.
- **Fixed-window rate limit.** A client can send up to 2× the limit across a minute boundary.
- **Single region, best-effort shared state.** Breaker updates are read-modify-write without locks,
  so two instances can briefly disagree. During a Redis outage each instance has its own state
  (split brain) until Redis returns.
- **The request log is per instance and in memory** (lost on restart / Render sleep).
- **Mocks aren't real models.** Latency under chaos is simulated and says nothing about Groq/Gemini.
- No Grafana dashboard, load-test history, or Kubernetes (cut, see SPEC.md).

## More

- [docs/DEPLOY.md](docs/DEPLOY.md) — Upstash → Render → Vercel, step by step
- [docs/RUNBOOK.md](docs/RUNBOOK.md) — symptoms and fixes
- [docs/INTERVIEW.md](docs/INTERVIEW.md) — explaining this project
- [LEARN.md](LEARN.md) — what each slice built, questions, ways to break it
