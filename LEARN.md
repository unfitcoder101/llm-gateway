# LEARN.md — what was built, slice by slice

Each slice: what was built, 3 questions you should be able to answer, 2 ways to break it on purpose.

## Slice 1 — endpoint + required headers + x-served-by

**Built**
- `POST /v1/chat/completions` (OpenAI-style body, must contain a `messages` list).
- `core/headers.py`: `missing_header()` returns the first missing/blank of
  `x-tenant`, `x-feature`, `x-request-id` → 400 whose message names that header.
  `too_long_header()` rejects values over 128 chars.
- Response headers: `x-served-by` (provider that answered) and `x-request-id` echoed back.
- `GET /health` (process is alive) and `GET /ready` (503 if no provider is configured).
- `providers/openai_compat.py`: one class for Groq and Gemini, since both offer an
  OpenAI-compatible endpoint. The server forces its own model name.
- `config.py`: every tunable default in one dataclass; `.env` is loaded only via python-dotenv.
- Run: `.venv/bin/uvicorn main:create_app --factory --reload`

**3 questions**
1. What is the difference between `/health` and `/ready`, and which one should a
   load balancer use to decide whether to send traffic?
2. Why does the gateway ignore the client's `model` field and use its own?
3. Why is a blank header (`x-tenant: "  "`) treated as missing, and why cap header length?

**2 ways to break it**
1. `curl -X POST localhost:8000/v1/chat/completions -H 'x-tenant: a' -d '{"messages":[]}'`
   → expect 400 naming `x-feature`.
2. Start with no keys in `.env` → `/ready` returns 503 and chat crashes (500) because
   there is no provider yet. (Fixed later: mock provider in slice 5, clear 503 in slice 2.)

## Slice 2 — failover across providers

**Built**
- `core/errors.py`: `ProviderError(kind=...)` with kinds `timeout`, `server_error`,
  `rate_limited`, `auth`, `bad_request`. Routing only looks at `kind`.
- `core/failover.py`: `route(providers, body)` tries providers in order, records an
  `Attempt(provider, outcome, latency_ms, status)` for each call, stops at the first success.
  `RouteResult.failovers` = how many times we moved to another provider.
- Any unexpected exception inside a provider is treated as `server_error` so a provider
  bug cannot crash the gateway.
- All providers failed (or none configured) → **503 `all_providers_down`** with the list
  of attempts, instead of a 500 stack trace.

**3 questions**
1. Why does failover catch *all* exceptions from a provider, not just `ProviderError`?
   What is the downside (hint: hiding real bugs)?
2. Why return 503 (not 500 or 502) when every provider is down?
3. With 3 providers in order, what is the worst-case latency of one request if every
   provider times out? (Work it out from the config timeouts — don't guess a measured number.)

**2 ways to break it**
1. Put an invalid `GROQ_API_KEY` in `.env` and a valid Gemini one → today it silently fails
   over to Gemini. That is wrong for 401/403 and is fixed in slice 3.
2. Set `PROVIDER_ORDER=` to a provider name with no key → `/ready` 503 and chat 503.

## Slice 3 — error types (no retry on 401/403)

**Built**
- `core/errors.py`: `classify_status()` maps HTTP status → kind
  (429 → rate_limited, 401/403 → auth, 5xx → server_error, other 4xx → bad_request).
  `parse_retry_after()` accepts seconds or an HTTP date and caps at 300 s.
- The Groq/Gemini adapter turns httpx timeouts → `timeout`, connection errors → `server_error`.
- `core/failover.py` rules per kind:
  | kind | retry same provider? | fail over? |
  |---|---|---|
  | timeout / server_error | yes, `retries` times (default 1), backoff `base*2^n + jitter` | yes |
  | rate_limited (429) | no | yes, and the provider is skipped until Retry-After passes (`Cooldowns`) |
  | auth (401/403) | no | **no** → 502 `provider_auth_error`, logged at ERROR |
  | bad_request (other 4xx) | no | no → 502 `provider_rejected_request` |
- A "gate" object (`skip_reason`, `record`) is how failover asks "should I skip this
  provider?" and reports outcomes. Today it is `Cooldowns`; slice 4 adds the breaker to it.

**3 questions**
1. Why is silently failing over on a 401 dangerous for an operator, even though the
   user would still get an answer?
2. What problem does *jitter* solve that plain exponential backoff does not?
3. Why cap Retry-After at 300 s instead of trusting the provider's header completely?

**2 ways to break it**
1. Set `GROQ_API_KEY=wrong` in `.env` and send a request → expect 502 `provider_auth_error`
   naming groq, and **no** Gemini answer.
2. Set `read_timeout_s` very low (e.g. 0.01 in config) → every real call times out, is
   retried once, then fails over; watch the `attempts` list in the 503 body.

## Slice 4 — circuit breaker

**Built**
- `core/breaker.py` (pure logic, no I/O, takes `now` as an argument):
  - CLOSED: sliding window of last 10 results. ≥5 samples and ≥50% failures → OPEN.
  - OPEN: skip the provider for 30 s (`cooldown_left()` tells the UI how long).
  - HALF_OPEN: let up to 3 probe calls through. First success → CLOSED (window cleared);
    any failure → OPEN with a fresh 30 s timer.
  - Safety net: if probes were admitted but never reported (cancelled request), re-arm
    them after another `open_s`, so the breaker can't get stuck half-open.
  - `BreakerState` ↔ dict, ready to store in Redis (slice 6).
- `core/health.py`: `HealthGate` = 429 cooldown + breaker, stored in a key/value store
  (`MemoryStore` for now). Only `ok`, `timeout`, `server_error` move the breaker;
  429 uses the cooldown, 401/403/400 never touch it.
- Slice-3 `Cooldowns` was folded into `HealthGate` (one gate, less code).
- Test `test_breaker_opens_skips_then_closes_after_recovery` covers the definition-of-done
  item "breaker closes again after recovery".
- All thresholds are config defaults from SPEC.md, not measured values.

**3 questions**
1. Why require a minimum of 5 samples before the breaker can open?
2. Why should a 401 or a 429 *not* count as a breaker failure?
3. Why does the breaker take `now` as a parameter instead of calling `time.time()` itself?

**2 ways to break it**
1. Send requests while a provider returns 500s: after 3 requests (each = 1 call + 1 retry)
   the breaker opens and the provider shows `skipped_breaker_open` in the attempts list.
2. Set `BREAKER_OPEN_S=1` and flap the provider (fail/ok every second): watch it bounce
   between OPEN and HALF_OPEN — that's why open time shouldn't be too short.

## Slice 5 — mock provider + chaos switch + /status

**Built**
- `providers/mock.py`: **mock** provider, not a real LLM. Canned OpenAI-style reply starting
  with `[mock]`, `"model": "mock"`, `is_real=False`. Its name *must* contain "mock"
  (constructor raises otherwise). Default chain: `groq → gemini → mock-a → mock-b`; two mock
  instances so the public demo can show failover without touching real providers.
- `core/chaos.py`: `ChaosSwitch` stores `ok|fail|slow` per provider in the same store as the
  breaker. `ChaosProvider` wraps **every** provider: `fail` raises a simulated 503,
  `slow` sleeps `CHAOS_SLOW_S` (default 3 s, config) before the real call.
- `POST /chaos/{provider}?mode=fail|slow|ok`: mocks are open to anyone; real providers need
  `x-chaos-token` = `CHAOS_TOKEN` (constant-time compare). No token configured → real
  providers cannot be chaos'd at all.
- Failover now enforces its own deadline per call (`connect + read` = 12 s by default) with
  `asyncio.wait_for`, so even non-HTTP providers can time out.
- `GET /status`: per provider `name`, `kind` (real/mock), `chaos`, `breaker`,
  `cooldown_left_s`, `rate_limit_left_s`, window counts; plus the last 50 requests
  (newest first) with `served_by`, `status`, `latency_ms`, `failovers`, `attempts`.
- `scripts/chaos_demo.sh [url]`: breaks mock-a and prints x-served-by moving to mock-b.
- Live check done locally: x-served-by moved mock-a → mock-b after `chaos/mock-a?mode=fail`,
  breaker opened, both failed → 503. (Simulated failures.)

**3 questions**
1. Why wrap providers with chaos (decorator pattern) instead of adding a `fail` flag inside
   each provider class?
2. Why is `/chaos` on a mock open to the public, but on a real provider token-protected —
   what could an attacker do with chaos on a real provider?
3. A "skipped_breaker_open" attempt is not counted as a failover. Why is that the more
   honest number?

**2 ways to break it**
1. `CHAOS_SLOW_S=15` and `chaos/mock-a?mode=slow` → the call exceeds the 12 s deadline,
   becomes a `timeout`, is retried once (~24 s+), then fails over. Feel how slow
   "slow" is compared with "fail" — that's why breakers matter for latency.
2. Set both mocks to `fail` and keep sending → 503 `all_providers_down`; flip one back to
   `ok` and see how long until it serves again (breaker open time, then a probe).

## Fix — strip provider "reasoning" from responses

Some models send back their private "thinking" in a `reasoning` field next to the answer.
`core/sanitize.py` removes it (top level and inside each `choices[i].message`) just before
the gateway replies, for every provider. Odd-shaped responses are passed through untouched.
Test: `tests/test_sanitize.py` (a fake Groq reply with reasoning → caller never sees the word).

## Check — breaker trip rule vs SPEC.md

Rule in `core/breaker.py`: keep the last 10 results; trip when there are **at least 5 results
(successes count too)** and **failures ÷ results ≥ 50%**. This matches SPEC.md, so no code change.
Why Groq tripped after 4 failed attempts: one successful Groq call earlier + 4 failures
(2 requests × 1 call + 1 retry) = 5 samples, 80% failed → open. Four failures with *no*
earlier success would not trip. Retries count as separate samples.
New tests pin this: 4 failures alone stay closed; 1 ok + 4 fails opens; 4/9 stays closed; 5/10 opens.

## Slice 6 — Redis shared state with in-memory fallback

**In plain English**
Breaker state, 429 cooldowns and the chaos switch now live in Redis, so two gateway copies
agree on "mock-a is broken". If Redis dies, the gateway keeps answering: it prints one loud
`REDIS UNREACHABLE` warning, switches to its own memory, and pings Redis every 2 s in the
background. When Redis answers again it prints `REDIS BACK` and switches back.
While on memory, the copies stop sharing state (each learns about failures on its own).

**Built**
- `core/state.py`: `FallbackStore` — Redis with a 0.25 s deadline per call, client retries
  turned off, memory fallback, background reconnect, `try_reconnect()`.
- `core/metrics.py`: `redis_fallback_total` (counts every state read/write served from memory
  because Redis was down — one chat request does several, so it rises faster than requests)
  and `redis_up` (1/0). `GET /metrics` exposes them (the rest of the metrics come in slice 8).
- `/status` now shows `state_backend: "redis" | "memory"`.
- `REDIS_URL=` (empty) = memory only on purpose, no warnings.
- Tests: fake-Redis unit tests + two real `redis-server` tests (two instances share state;
  kill Redis → still 200, counter rises → restart → back on Redis).
- Measured locally (mock providers, simulated): killed Redis, next 3 requests all 200,
  `redis_fallback_total` went 0 → 24, `redis_up` 1 → 0, back to Redis within the 3 s I waited.

**3 questions**
1. Why don't we try Redis on every call while degraded, and what would that cost each request?
2. When Redis comes back, why do we throw away what was written to memory instead of copying it in?
3. What can go wrong when two instances do read-modify-write on the same breaker key at the
   same moment? (Hint: last write wins — fine for a demo, what would you use for real?)

**2 ways to break it**
1. `redis-cli shutdown nosave` while sending requests → answers keep coming, `/status` says
   `memory`, `/metrics` shows `redis_fallback_total` climbing; restart Redis and watch it flip back.
2. Run two gateways on one Redis, kill Redis, set `chaos/mock-a?mode=fail` on one of them →
   the other one doesn't know (state split brain until Redis returns).

## Slice 7 — public-demo safety

**In plain English**
Anyone on the internet can hit the demo, so by default they only ever talk to the mocks.
Groq/Gemini are used only when the server has `DEMO_USE_REAL_PROVIDERS=true` **and** the
caller sends `Authorization: Bearer <GATEWAY_API_KEY>` (checked in constant time). A wrong
key is not an error: you are just treated as public (mock only). Each IP gets 30 requests a
minute, the whole demo gets 500 a day, prompts are capped in size, and answers are capped in
length. Browsers may only call from allowlisted origins and can never send the chaos token.

**Built** (`core/safety.py`, wired in `main.py`)
- `real_providers_allowed()` — flag AND key; empty key = nobody gets real providers.
- Per-IP fixed-window limit (`rl:<bucket>:<ip>:<minute>` counter, 429 + Retry-After);
  separate buckets for chat and `/chaos`. `X-Forwarded-For` only if `TRUST_PROXY_HEADERS=true`.
- Daily cap (`cap:<utc-day>` counter, 429 `daily_cap_reached`, Retry-After = until UTC midnight),
  counted after validation so rate-limited or malformed requests don't burn it.
- Counters use `store.incr()` → Redis `INCR` + `EXPIRE NX`, or memory with TTL if Redis is down.
- `clamp_body()` — ≤ 50 messages, ≤ `MAX_INPUT_CHARS` text (string or content parts) → else 413;
  forwards only `messages, max_tokens, temperature, top_p, stop`; `max_tokens` always set and
  ≤ `MAX_OUTPUT_TOKENS` (drops `stream`, `tools`, `n`, ...).
- CORS allowlist from `ALLOWED_ORIGINS`; `x-chaos-token` deliberately not an allowed header;
  `x-served-by` exposed so the frontend can read it.
- Chaos: mocks open to everyone (rate limited); real providers still need `x-chaos-token`.
- Test default caller now carries the key; new tests use `PUBLIC_HEADERS` for anonymous callers.

**3 questions**
1. Why is a wrong gateway key treated as "public" instead of returning 401? What does each
   choice reveal to an attacker?
2. A fixed one-minute window lets a client send 30 at 00:59 and 30 at 01:00. Is that a
   problem here, and what would a sliding window or token bucket change?
3. Why is trusting `X-Forwarded-For` dangerous when there is no proxy in front?

**2 ways to break it**
1. `for i in $(seq 35); do curl -s -o /dev/null -w "%{http_code} " ...; done` → 200 ×30 then 429s.
   Then add `-H "x-forwarded-for: 1.2.3.$i"`: still limited (proxy headers not trusted). Set
   `TRUST_PROXY_HEADERS=true` and watch the limit become useless — that's the lesson.
2. Send `max_tokens: 100000, stream: true, tools: [...]` with a public request and a 5,000-char
   prompt → 413; shorten it → 200 and the provider only ever sees `max_tokens: 256`.

## Slice 8 — Docker Compose + Prometheus metrics

**In plain English**
The gateway now reports what it is doing as numbers Prometheus can collect every 5 s: how
long requests take, how many failed, how often it failed over, which breakers are open, and
whether it fell back from Redis. `docker compose up --build` starts three small containers:
the gateway, Redis, and Prometheus (http://localhost:9090). Grafana is left out on purpose.

**Built**
- `core/metrics.py`: `gateway_request_duration_seconds{served_by}` (histogram),
  `gateway_requests_total{status,served_by}` (error rate = 5xx share), `gateway_failovers_total`,
  `gateway_provider_attempts_total{provider,outcome}`, `gateway_breaker_state{provider}`
  (0/1/2, refreshed on every scrape), plus `redis_fallback_total` / `redis_up`.
  Labels never include tenant, feature or request id (unbounded values would explode
  Prometheus memory and could leak customer names). Rejected requests count as `served_by="none"`.
- `Dockerfile`: `python:3.13-slim`, non-root user, only runtime files copied, stdlib healthcheck.
  `.dockerignore` keeps `.env`, `.git`, tests and docs out of the image.
- `docker-compose.yml`: gateway (256 MB cap) + `redis:7.4-alpine` (no disk, 32 MB maxmemory)
  + `prom/prometheus:v3.5.0` (2-day / 200 MB retention). `.env` reaches the gateway via
  `env_file`; `REDIS_URL` is overridden to `redis://redis:6379`.
- `ops/prometheus.yml` (scrape every 5 s) and `ops/prometheus-rules.yml`: recorded error ratio,
  p95 latency, failover rate; alerts `BreakerOpen` and `RedisFallback`.
- Not run in Docker yet: Docker Desktop wasn't running. Compose file validated
  (`docker compose config --quiet`), YAML parsed, `/metrics` checked live under uvicorn.
- Note: `redis_up` is 0 when `REDIS_URL` is empty on purpose, so `RedisFallback` would fire
  in that mode — expected; in compose Redis is always configured.

**3 questions**
1. Why is `x-tenant` a bad Prometheus label even though it would make nice per-customer graphs?
2. The breaker gauge is computed when Prometheus scrapes, not when the breaker changes.
   What could you miss between two 5 s scrapes?
3. Why is p95 latency computed in Prometheus from histogram buckets instead of the gateway
   exporting "p95" directly — and why is it only an estimate?

**2 ways to break it**
1. `docker compose stop redis` while sending requests → still 200; in Prometheus graph
   `redis_up` drop to 0, `redis_fallback_total` climb, and the `RedisFallback` alert fire after 30 s.
   `docker compose start redis` → back to 1.
2. `curl -X POST "localhost:8000/chaos/mock-a?mode=fail"` and send traffic → graph
   `gateway_breaker_state{provider="mock-a"}` jump to 2 and `rate(gateway_failovers_total[1m])`
   rise; set it back to `ok` and watch the breaker return to 0 after ~30 s + a probe.

## Slice 9 — control-room frontend (React + Vite, plain CSS)

**In plain English**
A dark "ops control room" page that polls the gateway's `/status` every 2 s. Top strip: link
up/down, state backend (redis/memory), requests today vs the daily cap, rate limit left for your
IP. A one-line "what just happened" sentence explains the last few requests. Four provider
cards (groq, gemini, mock-a, mock-b) show breaker state with a live countdown to half-open,
last call latency, and a 50-cell "traffic path" of which requests that provider served. Only
the MOCK cards have chaos buttons; real providers show a lock and "operator only". A send box
fires a real public request (no key) and shows x-served-by, x-request-id, browser-measured
latency and the reply; 429 shows a Retry-After countdown, 413 explains the size limit, and an
unreachable gateway shows a banner instead of crashing. A failover timeline (SVG) colours each
of the last 50 requests by who served it, with a tick on top when a failover happened.

**Built**
- `frontend/` — deps: react, react-dom, vite, @vitejs/plugin-react, vitest (≈45 MB node_modules, git-ignored).
- `src/lib/narrate.js` (sentence builder) and `src/lib/countdown.js` (breaker countdown) are pure
  functions with Vitest tests; `Panels.test.jsx` renders the panels to HTML with real-shaped data.
- `src/api.js` sends only public headers. The built bundle was scanned: no key names, no
  `authorization`, no `x-chaos-token`. The gateway URL comes from `VITE_GATEWAY_URL`.
- Gateway: `/status` now includes `usage` (requests today, daily cap, rate limit left for the
  caller's IP) — read-only, polling it doesn't use up the rate limit.
- CORS checked live: origin `http://localhost:5173` passes preflight; `x-served-by`,
  `x-request-id`, `retry-after` are readable from the browser.
- Not done: a visual check in a real browser (the Chrome extension wasn't connected).

**3 questions**
1. Why must nothing secret ever go in a `VITE_` variable?
2. The breaker countdown keeps ticking between polls. Where does the number come from, and
   what happens if the laptop clock is wrong? (Hint: it only uses *differences* of the browser clock.)
3. Why poll `/status` every 2 s instead of using WebSockets — what would you gain and pay?

**2 ways to break it**
1. Stop the gateway while the page is open → red DOWN banner, last data dimmed, no crash;
   start it again → LIVE within 2 s.
2. Click send 31 times in a minute → 429 with a countdown on the button; or paste 5,000
   characters → 413 explanation.

## Slice 10 — scripts, load test and CI

**In plain English**
Three scripts let you poke the gateway without the UI, and GitHub runs every test on each push.
- `scripts/smoke.sh [url]` — health, ready, one public chat request (must have x-served-by),
  one metrics scrape. Stops with exit code 1 at the first failure (checked: gateway down → 1).
- `scripts/chaos_demo.sh [url]` — only touches providers the gateway labels `mock`. Prints a
  table (#, x-served-by, status, ms measured by curl), breaks mock-a, ends with the breaker
  summary from `/status`, then sets mock-a back to `ok`.
- `scripts/load_test.py` — httpx + asyncio, public headers so only mocks are used. Phase 1:
  N requests healthy. Phase 2: mock-a set to fail and ONE request timed alone = the measured
  failover time. Phase 3: N requests with mock-a broken. Prints p50/p95/error rate computed from
  that run, labelled "simulated, mock providers, local machine". Refuses to run if the rate
  limit or daily cap would block it. Writes `docs/results/load-test-mock.txt` only with `--save`
  (not run with --save by me; no numbers are pre-filled anywhere).
- `.github/workflows/ci.yml` — Python 3.13 + pytest (real-Redis tests skip: no redis-server on
  the runner), shell syntax check, Node 22 `npm ci`/test/build, `docker compose config --quiet`,
  and a `docker build` of the gateway image. No secrets.

**3 questions**
1. p95 vs average: why does p95 tell you more about a failover than the mean does?
2. Why does the load test time the failover request *alone* instead of taking it from the
   concurrent burst?
3. Why does CI pass without Redis — and what does that mean you have NOT tested in CI?

**2 ways to break it**
1. Run `load_test.py` against a gateway with the default 30/min limit → it refuses with a hint
   instead of producing garbage numbers made of 429s.
2. Run `chaos_demo.sh` twice within 30 s → the second run's "healthy" rows show mock-b, because
   mock-a's breaker is still open from the first run. That's correct behaviour, not a bug.

## Slice 11 — deployment config, README, runbook, interview notes

**In plain English**
Everything needed to put the demo online, written down but not executed: Upstash holds Redis,
Render runs the gateway container, Vercel serves the control room. `docs/DEPLOY.md` walks through
it click by click, with curl checks after each step. The README explains the project, draws the
architecture, and lists what it does *not* do. The runbook maps symptoms to log lines and fixes;
the interview notes explain the design in plain words.

**Built**
- `render.yaml` — Docker web service on the free plan, health check `/health`. Secrets are
  listed by name with `sync: false` (Render asks for them; nothing stored in git).
  `DEMO_USE_REAL_PROVIDERS=false`, `TRUST_PROXY_HEADERS=true`, `PORT=8000`.
- Dockerfile now listens on `$PORT` (default 8000) so any host can choose the port.
- `REDIS_TIMEOUT_S` is now settable from the environment (Upstash over TLS from another region
  may need more than 0.25 s).
- `frontend/vercel.json` — Vite build, `dist/`, a few safe security headers; `VITE_GATEWAY_URL`
  is the only frontend variable.
- `docs/DEPLOY.md`, `README.md` (Mermaid diagram, request flow, safety model, local run, tests,
  real-provider curl that never prints the key, "What this does NOT do yet"), `docs/RUNBOOK.md`,
  `docs/INTERVIEW.md`. No performance numbers anywhere; the README points to `load_test.py`.
- Not done by me: deploying, pushing, building/running the Docker image.

**3 questions**
1. Why must `TRUST_PROXY_HEADERS` be `true` on Render but `false` on your laptop?
2. Why does the order Upstash → Render → Vercel → back to Render (CORS) matter?
3. After a Render free-tier sleep, which state survives and which is lost? Why?

**2 ways to break it**
1. Deploy with `ALLOWED_ORIGINS` missing the Vercel URL → curl works but the UI shows
   "unreachable" and DevTools shows a CORS error. Fix the variable, redeploy.
2. Put the Upstash database on another continent → `/status` flips to `memory` and logs show
   `REDIS UNREACHABLE`; raise `REDIS_TIMEOUT_S` and watch it settle on `redis`.

---
## Platform build log (branch `platform`)

### Phase 0-2 (quality baseline, evals + tracing, reliability + streaming)
Learned: tests must exercise failure (Redis killed, provider stalls), not only the happy path. Mutation testing (mutmut) showed 21% of mutants survived the first time: line coverage said 94% but boundary conditions were untested. Atomic Lua scripts need identical in-memory twins so both paths are tested. Streaming has a commit point: after the first byte you cannot fail over without duplicating output. Details: `docs/CONCEPTS.md` 1-8, `docs/STREAMING.md`, `docs/RELIABILITY-GUARANTEES.md`, `docs/results/mutation.md`.

### Phase 3 (agent, bench, run-level forensics)
Learned: observed failure (a fact in the trace) and inferred cause (a hypothesis) must be stored apart. The gateway cannot see a 200 response with junk (`bad_json`): the bench shows protections do not help there, which is why output validation exists. Path confinement needs `realpath` before comparing. Details: `docs/CONCEPTS.md` 9-10, `docs/BENCH.md`.

### Phase 4 (cache, routing, learned router)
Learned: a semantic cache fails silently when wrong, so measure wrong-hit rate before enabling it; a character-hash embedder cannot do semantics at all, and even MiniLM reuses ~10-13% of near-misses at 0.9-0.95. Cascades only catch checkable failures. Train offline, serve without PyTorch (a parity test ties the two). Details: `docs/CONCEPTS.md` 11-13, `docs/ROUTING-CACHE.md`, ADR 0007.
Rebuild exercise: write `core/cache.py` from scratch, then the semantic sweep, and predict the threshold before running it.

### Phase 5 (prompt rollouts, canary rollback, guardrails)
Learned: a prompt change is a deploy, so it needs a canary and an automatic rollback with a statistical rule; the stable-hash split keeps a caller on one variant. Peeking inflates false rollbacks. Guardrails by regex catch only known wordings (66% of my attack set, 4% false positives, evasive cases missed on purpose): the numbers are in `docs/results/guardrails-eval.md`. Details: `docs/CONCEPTS.md` 14-15.
Rebuild exercise: write the two-proportion test and the rollout class without looking, then prove with a test that equal variants never roll back.

### Phase 6-7 (experiments, SLO, platform panel, multi-replica)
Learned: write the expected result first and let a script compute the verdict. Two of eight hypotheses did not hold the way I wrote them: the 429 storm is handled by the cooldown (not the breaker), and checking a canary after every request inflated false rollbacks to about 26% at alpha 0.05 (fixed by a stricter default, 1 of 200 at 0.001). Burn-rate alerts need two windows so they fire fast and reset fast. With two replicas the breaker opened on A is respected by B through Redis; when Redis dies, each replica keeps its own limits and forgets the breaker. Details: `docs/EXPERIMENTS.md`, `docs/SLO.md`, `docs/MULTI-REPLICA.md`.
Rebuild exercise: write `experiments/run.py` for two of the eight faults and predict the numbers before running.

### Phase 8 (honesty pass: image, bad outputs, 429, claims, deploy security, review, exercises)
Learned: (1) a green test suite said nothing about the Docker image: `ml/` was never copied in, so `import main` crashed there; copy exactly what the Dockerfile copies into a temp tree and run the app from it. (2) HTTP 200 is not success: a reply that breaks the caller's contract is a failed call (`bad_output`), but counting it toward the breaker let one bad prompt take a single-provider setup offline, so it does not count by default (ADR 0008). (3) My 429 "storm" hypothesis was wrong, not the code: a 429 sets a cooldown and returns before the breaker, so the breaker stays closed. Write the hypothesis down, run, and keep the miss. (4) A claims ledger plus a test that every cited test and result file exists stops README numbers drifting from evidence. (5) `X-Forwarded-For`'s first entry is forgeable when the proxy appends; `PROXY_HOPS` picks the right one. (6) Writing exercise tests found a real bug (`window_decide` with limit 0 raised `IndexError`).
Rebuild exercise: do `exercises/` in order (headers, limiter, breaker, failover, first-failure) then predict-and-run each scene of `docs/WALKTHROUGH.md`.

### Phase 9 (run everything that was only written)
Learned: (1) running found what reading could not: SLO ratio queries returned "no data" when no 5xx series existed (`or vector(0)`), compose silently handed `.env` keys to the container (made a mocks-only override), `ci.yml` would have failed for a missing `pyyaml` and hard-coded `.venv` paths, and a mobile CSS rule of mine hid the scenario names. (2) A CI replay in a clean container is worth more than re-running in your own venv. (3) Re-running mutation testing after a code change found 9 real test gaps the old score hid; a score is only true for the code it ran on. (4) Generate README tables from the saved result and test that they match; hand-typed numbers drift. (5) Chain checks with `&&`, never `;` before `git commit`.
Rebuild exercise: stop Redis while sending requests and predict `redis_up` and `redis_fallback_total` before reading Prometheus; then break one SLO rule on purpose and watch promtool or the UI catch it.

### Deploy prep (Upstash compatibility, timeouts, polling, deploy checks)
Learned: (1) one error type hid two different situations: a Redis server that answers "no" (rejected command, quota) is not a Redis that is down, and treating both as "unreachable" would have made a quota error flap the whole gateway between redis and memory; split them, and give every weaker alternative a log line and a counter so nothing degrades quietly. (2) A single timeout was doing two jobs: the first call over TLS includes the handshake, so it needs more time than a command on an open connection; keep the longer allowance only until a connection has worked. (3) Count Redis commands by running the app against a recording fake, then pin the count in a test: `/status` was `3 x providers + 2` commands and one multi-key read made it 4. Free-tier limits are arithmetic you can do once you have the counts (a visible tab at 5 s is about 69,000 commands a day). (4) A deploy script is only worth trusting once it has failed on purpose: the tests break the Redis URL, the CORS origin and the frontend URL and check that the right row says FAIL and the exit code is 1.
Rebuild exercise: write `core/compat.py` from the three Lua scripts without looking, then write a test that kills EVAL support in a fake and shows two instances exceeding a limit.

### First live deployment (2026-12-24)
Five administrator-only redacted forwarding-chain observations established a stable client address followed by two changing proxy addresses. A forged prefix was retained; hop 0 allowed a new rate bucket, while hops 1 and 2 sometimes selected changing addresses. Hop 3 corresponds to the stable client on the observed Render deployment; the postdeploy suite passed with that configuration. A proxy header is not identity proof across arbitrary deployments: re-check topology and forged-header behavior when changing hosts. Mock-only browser recovery and canary tests demonstrate actual deployed infrastructure behavior under simulated faults, not real-model quality.

Restored-main deployment verification passed 11/11. At the end of the bounded burst, normal, forged single-address and forged two-address status requests all showed zero remaining allowance. The GitHub push workflow's four jobs completed successfully for `2f2da46`. Preserve this evidence and rerun the controlled comparison if the proxy chain changes.

### First opt-in real-provider pilot (2026-12-24)
The owner sent 20 real calls through a local ASGI gateway to a single Groq model; public demo traffic was still mock-only. The 20 saved responses yielded 20 HTTP successes and 20 deterministic passes. One label had been human-reviewed; the other 19 were drafts. All five sentiment examples were positive and all five instruction items tested lowercase. The reported 100–100% bootstrap interval is degenerate for an all-success sample, not a guarantee of model quality. Verify artifacts by hashing the dataset, rerunning deterministic scoring offline, and recomputing token usage, cost estimate, and percentiles. Distinguish measured local latency, configured mock delay, paid-rate reference estimate and actual invoice. A controlled pilot demonstrates integration; a balanced reviewed evaluation is a separate task. See [pilot evidence](docs/results/groq-pilot-2026-12-24/README.md).
