# Deploying: Upstash Redis → Render (gateway) → Vercel (frontend)

Do the three steps **in this order**: the gateway needs the Redis URL, and the frontend needs
the gateway URL. Dashboard button names change from time to time; if one is worded slightly
differently, look for the closest match.

Nothing in this guide puts a secret in git. Secrets are pasted into each provider's dashboard only.

Live deployment and bounded smoke-test evidence: [2026-12-24 report](results/live-deployment-2026-12-24.md).

---

## 0. Prepare two random secrets (on your laptop)

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # -> GATEWAY_API_KEY
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # -> CHAOS_TOKEN
```
Keep them in your password manager. They are not your Groq/Gemini keys; they are keys *to your gateway*.

---

## 1. Upstash Redis (shared state)

1. Go to https://console.upstash.com and sign in.
2. **Redis → Create Database**.
3. Name: `llm-gateway`. Type: the free option. **Region: pick the one closest to the Render region
   you will choose in step 2** (same continent at least). Every request does several Redis calls
   (counts below), and the gateway gives each command only `REDIS_TIMEOUT_S` (1.0 s) before it falls
   back to memory. Opening the TLS connection gets its own, longer `REDIS_CONNECT_TIMEOUT_S` (5.0 s).
4. Leave TLS enabled. Click **Create**.
5. On the database page, find the **Redis / TCP connection string** that starts with `rediss://`
   (two s = TLS). Copy it. That is your `REDIS_URL`.
   Do not use the REST URL/token — this gateway speaks the Redis protocol.
6. Check the free tier's command limit on the database page (500,000 commands per month when this
   was written, see "Upstash audit" below). The control-room UI polls `/status` (default every 5 s,
   `VITE_POLL_MS`) and each poll is 4 Redis commands, so a **visible** tab left open all day uses
   Redis commands even with no chat traffic. A hidden tab does not poll. The arithmetic is in
   "How many Redis commands" below.

---

## 2. Render (the gateway container)

1. Push this repo to your GitHub (you do this; nothing here pushes for you).
2. Go to https://dashboard.render.com → **New → Blueprint**.
3. Connect your GitHub account if asked, pick this repository. Render finds `render.yaml`.
4. Render lists the service `llm-gateway` (Docker, free) and asks for every variable marked
   `sync: false`. Fill in:

   | Variable | Value |
   |---|---|
   | `REDIS_URL` | the `rediss://...` string from Upstash |
   | `GATEWAY_API_KEY` | secret #1 from step 0 |
   | `CHAOS_TOKEN` | secret #2 from step 0 |
   | `ALLOWED_ORIGINS` | `http://localhost:5173` for now (you'll add the Vercel URL in step 4) |
   | `GROQ_API_KEY` / `GEMINI_API_KEY` | optional; leave empty for a mock-only demo |

   Already set by the file: `PORT=8000`, `DEMO_USE_REAL_PROVIDERS=false`,
   `TRUST_PROXY_HEADERS=true`, `PROXY_HOPS=3` (third address from the right on this observed deployment; verify the forwarding chain on yours), `REDIS_TIMEOUT_S=1.0`, `REDIS_CONNECT_TIMEOUT_S=5.0`.
5. Click **Apply** / **Create**. The first build takes a while (it builds the Docker image).
6. When it says **Live**, copy the URL, e.g. `https://llm-gateway-xxxx.onrender.com`.

**Free tier sleeps.** After some idle time Render stops the instance. The next request wakes it,
and that first request is slow (the container has to start). The UI shows a "gateway unreachable"
banner until it's up, then recovers by itself. In-memory state (the last-50 request log) is lost on
sleep; breaker/chaos/rate-limit state lives in Redis and survives.

### Verify the gateway

```bash
GW=https://llm-gateway-xxxx.onrender.com          # your Render URL

curl -s $GW/health                                  # {"status":"ok"} (may take a while if asleep)
curl -s $GW/ready
curl -s $GW/status | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['state_backend'], [(p['name'],p['kind']) for p in d['providers']])"
#   expect: redis  [... ('mock-a','mock'), ('mock-b','mock')]
#   'memory' here means the gateway cannot reach Upstash: check REDIS_URL / region / timeout.

scripts/smoke.sh $GW                                # health, ready, one public request, metrics

# public request -> must be served by a mock, never groq/gemini
curl -si $GW/v1/chat/completions -H 'content-type: application/json' \
  -H 'x-tenant: deploy-check' -H 'x-feature: verify' -H 'x-request-id: deploy-1' \
  -d '{"messages":[{"role":"user","content":"hi"}]}' | grep -i x-served-by
```
If `state_backend` says `memory` and the logs show `REDIS UNREACHABLE`, see the troubleshooting
table below (wrong URL, or a Redis region too far for the timeouts).

**One command for all of the checks above** (run it after step 4, when the frontend URL exists):

```bash
scripts/postdeploy_check.sh https://llm-gateway-xxxx.onrender.com https://llm-gateway-ui.vercel.app
```
It prints a PASS/FAIL table and exits 1 if anything failed: `/health`, `/ready`, `state_backend` is
`redis`, a public chat is served by a mock, CORS (preflight + `x-served-by` readable from the frontend
origin), a wrong origin is refused, admin/trace/run/rollout endpoints refuse without a token, streaming
on a mock, the frontend URL answers, no secret-looking string in any response, and the per-IP rate limit
returns 429. **The last check sends up to `rate_limit_per_min + 1` (31 by default) chat requests in a
row**; they use part of the public daily cap and your IP gets 429 on chat for about a minute. Pass
`--skip-burst` to leave that check out. The script sends no key or token of any kind. It was tested
against a local gateway with mock providers and a real local `redis-server`
(`tests/test_postdeploy_check.py`) and passed all 11 checks on the live diagnostic deployment on 2026-12-24.

Before pushing, `scripts/predeploy_check.sh` runs static checks (every `render.yaml` variable is read by
`config.py` and documented here, no real values in `render.yaml`, `frontend/vercel.json` parses, no
secret in any `VITE_` variable) plus ruff, mypy and the full test suite.

---

## 3. Vercel (the control-room frontend)

1. Go to https://vercel.com/new → **Import** this GitHub repository.
2. **Root Directory: `frontend`** (click Edit next to it). Framework preset: **Vite**
   (also set by `frontend/vercel.json`).
3. **Environment Variables**: add `VITE_GATEWAY_URL` = your Render URL (no trailing slash).
   Optional: `VITE_POLL_MS` (milliseconds between `/status` polls; default 5000, minimum 1000).
   Both are read **when the site is built**, so changing either needs a redeploy on Vercel. Never add a key or token here: every `VITE_` variable ends up in the public
   JavaScript.
4. Click **Deploy**. Copy the production URL, e.g. `https://llm-gateway-ui.vercel.app`.

---

## 4. Allow the frontend origin on the gateway (CORS)

1. Render → `llm-gateway` → **Environment** → edit `ALLOWED_ORIGINS`:
   `https://llm-gateway-ui.vercel.app,http://localhost:5173` (comma-separated, exact scheme + host,
   no trailing slash). Vercel *preview* deployments have different URLs and will be blocked unless
   you add them too.
2. Save → Render redeploys.

### Verify CORS and the UI

```bash
UI=https://llm-gateway-ui.vercel.app
curl -s -o /dev/null -D - -X OPTIONS $GW/v1/chat/completions -H "Origin: $UI" \
  -H "Access-Control-Request-Method: POST" \
  -H "Access-Control-Request-Headers: content-type,x-tenant,x-feature,x-request-id" \
  | grep -i access-control-allow-origin            # must echo your UI origin
```
Open the Vercel URL: the strip should say **LIVE** and **REDIS**. Click **fail** on mock-a, send a
few requests, and watch x-served-by change to mock-b (simulated failure).

---

## 5. Optional: real providers for yourself only

Public visitors stay on mocks. To let *your own* requests reach Groq/Gemini:
1. Render → Environment: set `GROQ_API_KEY` / `GEMINI_API_KEY`, and `DEMO_USE_REAL_PROVIDERS=true`.
2. Send the gateway key without printing it (from a local file that holds it, never in git):
   ```bash
   curl -si $GW/v1/chat/completions -H 'content-type: application/json' \
     -H 'x-tenant: me' -H 'x-feature: real' -H 'x-request-id: real-1' \
     -H "Authorization: Bearer $(grep '^GATEWAY_API_KEY=' .env | cut -d= -f2-)" \
     -d '{"messages":[{"role":"user","content":"Say hi in 5 words"}]}' | grep -i x-served-by
   ```
   Without the header (or with `DEMO_USE_REAL_PROVIDERS=false`) the same request is served by a mock.
   For this to work your local `.env` must hold the same `GATEWAY_API_KEY` as Render.

## 6. Settings added in Phase 8, and how to verify the deployed security

`render.yaml` now sets these explicitly (the app has the same defaults, so an older Render service works too):

| Variable | Value in `render.yaml` | What it does / when to change |
|---|---|---|
| `ADMIN_TOKEN` | `sync: false`, **leave blank** | Blank = `/trace`, `/runs`, `/rollouts` refuse everyone (HTTP 401). Set a long random string only if you want to read traces on the deployed gateway; send it as `Authorization: Bearer ...`. |
| `TENANT_KEYS` | `sync: false`, blank | Optional `tenant:key,...`; a tenant key can read only that tenant's traces. |
| `GUARDRAIL_MODE` | `flag` | `off`, `flag` (header only) or `block` (400/422). |
| `ENFORCE_CONTRACTS` | `true` | Validate replies when a request sends `x-expect: json` or `response_format`. |
| `BAD_OUTPUT_COUNTS_TOWARD_BREAKER` | `false` | See `docs/adr/0008-bad-output.md`. |
| `CACHE_ENABLED`, `ROUTING_MODE` | `false`, `off` | Cache/routing stay off in the public demo. |
| `PROXY_HOPS` | `3` | Index counted from the right, with 1 selecting the last address. On this deployed Render service, two changing proxy addresses followed the stable client address. A forged prefix was retained. Re-verify this chain when deployment topology changes. |

The Dockerfile also sets `TRACE_DB=/data/traces.db` (a writable directory for the non-root user; Render's disk is ephemeral, so traces vanish on redeploy). The UI's `platform` tab reads a static file, `frontend/public/platform-summary.json` (built by `scripts/build_platform_summary.py` from `docs/results/`); `frontend/vercel.json` needs no new variables.

Offline guarantee: `tests/test_as_deployed.py` runs the app with exactly this file's env (fake secrets, `.env` never read, real providers patched to fail the test if called).

### Verify the deployed security (run these against your Render URL)

```bash
GW=https://llm-gateway-xxxx.onrender.com
# 1. protected endpoints refuse everyone (expect 401 x4)
for p in /runs /rollouts /trace/anything /runs/x/diagnosis; do curl -s -o /dev/null -w "$p %{http_code}\n" $GW$p; done
# a valid gateway key is NOT an admin credential (expect 401)
curl -s -o /dev/null -w "key-as-admin %{http_code}\n" $GW/rollouts -H "Authorization: Bearer $GATEWAY_API_KEY"
# 2. public callers get a mock (expect x-served-by: mock-a or mock-b), even with the gateway key while the flag is false
curl -si $GW/v1/chat/completions -H 'content-type: application/json' -H 'x-tenant: sec' -H 'x-feature: verify' \
  -H 'x-request-id: sec-1' -d '{"messages":[{"role":"user","content":"hi"}]}' | grep -i x-served-by
# 3. tools and oversize bodies are refused (expect 400 then 413)
curl -s -o /dev/null -w "tools %{http_code}\n" $GW/v1/chat/completions -H 'content-type: application/json' -H 'x-tenant: sec' -H 'x-feature: v' -H 'x-request-id: sec-2' -d '{"messages":[{"role":"user","content":"x"}],"tools":[{"type":"function"}]}'
curl -s -o /dev/null -w "big %{http_code}\n" $GW/v1/chat/completions -H 'content-type: application/json' -H 'x-tenant: sec' -H 'x-feature: v' -H 'x-request-id: sec-3' -d "{\"messages\":[{\"role\":\"user\",\"content\":\"$(head -c 5000 /dev/zero | tr '\0' x)\"}]}"
# 4. chaos on a real provider needs the token (expect 401 or 403)
curl -s -o /dev/null -w "chaos-real %{http_code}\n" -X POST "$GW/chaos/groq?mode=fail"
# 5. the public demo works with no token (expect 200 200 200)
curl -s -o /dev/null -w "options %{http_code}\n" $GW/demo/options
curl -s -o /dev/null -w "agent-run %{http_code}\n" -X POST "$GW/demo/agent-run?task=copy-1&scenario=provider_down&protections=on"
curl -s -o /dev/null -w "public-runs %{http_code}\n" $GW/public/runs
# 6. is X-Forwarded-For forgeable? send 40 requests, each with a different forged first entry.
#    If no 429 occurs within the rolling 60-second window, inspect the forwarding chain and time the burst.
for i in $(seq 40); do curl -s -o /dev/null -w "%{http_code} " $GW/v1/chat/completions -H 'content-type: application/json' \
  -H 'x-tenant: sec' -H 'x-feature: v' -H "x-request-id: xff-$i" -H "X-Forwarded-For: 10.9.8.$i" \
  -d '{"messages":[{"role":"user","content":"hi"}]}'; done; echo
# 7. secrets never appear in public responses (expect no output)
curl -s $GW/status $GW/metrics | grep -iE "gsk_|AIza|rediss://|$GATEWAY_API_KEY" || true
```
The live post-deployment script and a separate anonymized forwarding-chain diagnostic were run on 2026-12-24. The individual commands above are additional checks; do not infer that every one was executed on the deployed service. Offline equivalents are in `tests/test_as_deployed.py`.

## Upstash audit: every Redis command the gateway uses

Method: the commands below were found by reading `core/state.py`, `core/atomic.py` and `core/compat.py`
(the only code that talks to Redis; `grep` for `.redis.` finds nothing else). Each was checked against
Upstash's own command pages (read on 2026-12-21). "Supported" means the page lists the command and the
exact option we use. **Nothing here was run against a real Upstash database.**

| Command (where) | Used for | Upstash page (https://upstash.com/docs/redis/...) | Verdict |
|---|---|---|---|
| `GET` (`get_json`) | breaker, cooldown, chaos, cap counter | `commands/string/get` | supported |
| `MGET` (`get_many_json`) | `/status` reads many keys in one command | `commands/string/mget` | supported (billed as one command: stated on the TypeScript-SDK page only; **not confirmed for a TCP client**) |
| `SET key v [PX ms]` (`set_json`) | breaker state, cooldown, chaos | `commands/string/set` | supported |
| `SET key v PX ms NX` (`set_nx`) | idempotency claim | `commands/string/set` | supported (page: choose at most one condition and one expiry; we use one of each) |
| `INCR` (`incr`) | daily cap | `commands/string/incr` | supported |
| `EXPIRE key s NX` (`incr`) | expiry on first increment only | `commands/generic/expire` | supported (`NX` is in the syntax). **Fallback if a server rejects it:** `INCR`, then `TTL`, then plain `EXPIRE` (same result, one more command) |
| `DEL` (`delete`) | idempotency release | `commands/generic/del` | supported |
| `PING` (reconnect, warm-up) | health probe | `commands/connection/ping` | supported (not billed) |
| `ZCOUNT key min +inf` (`window_count`) | `/status` usage strip | `commands/sorted-set/zcount` | supported |
| `EVAL` with 1 key (`sliding_window`, `take`, `give_back`) | atomic limiter and budgets | `commands/scripting/eval` | supported; takes Upstash's global script lock (page); billed as 1 + one per `redis.call` inside |
| inside the Lua scripts: `ZREMRANGEBYSCORE key -inf x`, `ZCARD`, `ZADD`, `ZRANGE 0 0 WITHSCORES`, `PEXPIRE`, `GET`, `INCRBY`, `TTL`, `EXPIRE`, `EXISTS`, `SET ... KEEPTTL` | the three scripts in `core/atomic.py` | `commands/sorted-set/{zremrangebyscore,zcard,zadd,zrange}`, `commands/generic/{pexpire,ttl,exists}`, `commands/string/{incrby,set}` | each listed with the option we use |

Not used anywhere: `EVALSHA`, `SCRIPT LOAD`, pipelines, `MULTI/EXEC`, `WATCH`, pub/sub, blocking
commands, `KEYS`/`SCAN`. We always send the whole script with `EVAL`, so a cold script cache
(`NOSCRIPT`) cannot happen.

**What if Upstash rejects something anyway?** Nothing degrades quietly:

* A rejected `EXPIRE NX` or `EVAL` (error text says unknown command / unsupported / syntax error)
  switches that one feature to plain commands. The Lua alternative is **not atomic** (two gateway
  instances can both pass the limit by a small amount). Each switch logs one `REDIS FEATURE UNSUPPORTED`
  warning and bumps `redis_unsupported_total{feature}`; every operation done the weaker way bumps
  `redis_compat_ops_total{op}`.
* Any other error reply (for example a quota error) is **not** treated as an outage: the call is served
  from memory, `redis_command_errors_total{op}` and `redis_fallback_total` go up, and a
  `REDIS COMMAND REJECTED` warning is logged (at most once a minute per operation). `/status` keeps saying
  `redis` because the connection works; the metrics and logs are how you see it.
* A connection failure or timeout is the old behaviour: `REDIS UNREACHABLE`, `redis_up` 0, memory state,
  ping every 2 s, `REDIS BACK` on recovery.

Tests with fakes: `tests/test_redis_remote.py`. These prove our handling, not Upstash's behaviour.

**Limits (Upstash pricing and billing pages, `overall/pricing` and `overall/billing`):** free plan 500K
commands per month, 10,000 commands per second, 10 MB request size, 250 MB data. `PING`, `AUTH`, `INFO`
and similar are not billed. `EVAL` is billed as 1 + the `redis.call`s inside it. The pages do **not**
say what happens when the 500K is used up, nor the free plan's connection limit. We could not confirm
either; watch the Upstash dashboard.

TLS: Upstash says TLS is always on and cannot be turned off (`howto/connect-client`), so `REDIS_URL`
must start with `rediss://`. redis-py picks its TLS connection class from that scheme
(`tests/test_redis_remote.py::test_rediss_url_uses_tls_and_both_timeouts_are_applied`); a real TLS handshake
was not run.

## How many Redis commands does one request make?

Counted by running the real app against a recording fake (`tests/test_redis_load.py`, which fails if
the numbers change), then adding the commands inside each Lua script from `core/atomic.py`.

| Request | Commands the gateway sends | Commands Upstash bills |
|---|---|---|
| `GET /status` (any number of providers) | **4**: 2 `MGET` (breaker+cooldown keys; chaos keys), 1 `ZCOUNT`, 1 `GET` | 4 (if `MGET` counts as one) |
| `POST /v1/chat/completions`, plain, first mock answers | **9**: `EVAL` (rate limit), `INCR` + `EXPIRE NX` (daily cap), 4 `GET` + 2 `SET` (provider gate and chaos switch) | **13**: the `EVAL` counts 1 + 4 inside |
| startup | 1 `PING` | 0 (not billed) |

Before this change `/status` made `3 x providers + 2` commands (8 with two mock providers, 14 with four).
Chat requests with an `Idempotency-Key`, tenant budgets, retries or failover make more; those paths were
not counted.

What that means for the free plan (500,000 commands per month), by arithmetic on the numbers above:

* One tab **kept visible** all day at 5 s: 17,280 polls x 4 = 69,120 commands per day, about 7 days to
  use the month. At `VITE_POLL_MS=15000`: 23,040 per day, about 21 days. A hidden tab does not poll.
* Chat is capped by `DAILY_CAP` (500 per day by default): at most 500 x 13 = 6,500 commands per day.

## Troubleshooting

"Verified" = checked in this repo's code or tests, or on the cited vendor page. "Unverified" = reasoned
from documentation or still awaiting a deployment-specific test. Run
`scripts/postdeploy_check.sh` first; its FAIL row usually names the problem.

| Symptom | How to confirm | Fix |
|---|---|---|
| **UI banner "Gateway unreachable at ..."** (CORS) | The banner prints the URL it is calling. Browser console says "blocked by CORS policy". `curl -si -H "Origin: $UI" $GW/health \| grep -i access-control-allow-origin` prints nothing. Verified: the gateway only answers origins listed in `ALLOWED_ORIGINS` (`main.py`), compared as exact strings. | Set `ALLOWED_ORIGINS` on Render to the exact Vercel origin: `https://name.vercel.app`, no trailing slash, `https` not `http`. Preview deployments have different URLs and need adding. If the banner shows `http://localhost:8000`, the URL is the problem, not CORS (see the Vercel row). A sleeping Render instance shows the same banner until it wakes (unverified: how long). |
| **`/status` says `memory`, not `redis`** | `curl $GW/status`; Render logs contain `REDIS UNREACHABLE (<error>)`; `redis_up 0` in `$GW/metrics`. Verified in `core/state.py`. If the logs show nothing: `REDIS_URL` was set to an empty value, which means memory-only on purpose (`main.py`). | Check `REDIS_URL` is the TCP string from Upstash and starts with `rediss://` (Upstash docs: a non-TLS client gets a connection reset). Check the password in it. If the error is a timeout, raise `REDIS_CONNECT_TIMEOUT_S` (e.g. 10) and/or `REDIS_TIMEOUT_S` (e.g. 2.0) and redeploy, or move the Upstash database to a region near Render. The gateway keeps serving from memory and reconnects by itself (ping every 2 s). `REDIS COMMAND REJECTED` lines instead mean Redis answered with an error: read the message (possibly the plan's command limit; unverified). |
| **Render build failure or 502** | Render deploy log (build step) or service log. Verified: the image was built and run on a Mac in Phase 9 (Docker was **not** started in this prep). The `Dockerfile` binds `0.0.0.0` and `$PORT` (default 8000). Render's docs say a web service must bind `0.0.0.0` on the `PORT` it provides. | Build error: read the first red line of the build log (an unpinned or failing dependency is the usual cause; the project needs Python 3.13 in the image). 502 right after a deploy or a long idle: the instance is still starting; wait and retry (unverified how long). 502 that does not go away: see the PORT row. |
| **Slow first request** | The first call after idle takes much longer than later ones. Cold-start duration has not been measured systematically. | Expected on the free plan: the container is stopped when idle and starts on the next request (stated in this guide's step 2; the exact idle time was not confirmed on Render's pages). The gateway opens its Redis connection at startup (`warm_up`) so the first user request does not pay the TLS handshake. Keep the first request a `/health` ping, or accept it. A paid instance does not sleep. |
| **Wrong PORT** (deploy never goes Live, health check fails, 502) | Render log shows no `Uvicorn running on http://0.0.0.0:<port>`, or a port different from the `PORT` variable. Verified: `CMD` uses `${PORT:-8000}`, and `render.yaml` sets `PORT=8000`, so they agree. | Do not override the Docker start command in Render. Keep `PORT` as in `render.yaml`, or delete the variable and let Render supply its own (Render's docs name 10000 as its default; the `CMD` follows whatever is set). |
| **429 immediately, for everyone**, or no 429 during a timely bounded burst | Compare `usage.rate_limit_left` after a normal request and with a controlled forged forwarded header. | On this deployment, hop 0 trusted a forged prefix and hops 1 and 2 selected changing proxy addresses. Hop 3 selects the observed stable client address. Verify the chain and rerun `scripts/postdeploy_check.sh` when topology changes. |
| **Vercel blank page, or UI calls the wrong gateway** | Blank: browser console error and the Vercel build log. Wrong gateway: the banner and footer print the URL being polled; verified in `frontend/src/api.js`: `VITE_GATEWAY_URL` is baked in at build time and falls back to `http://localhost:8000` when unset. | Root Directory must be `frontend` (step 3). Set `VITE_GATEWAY_URL` (no trailing slash) for the **Production** environment, then **redeploy**: editing it does not change an existing build. A blank page with a clean console is unverified; check the build log for a failed `npm ci` or `vite build`. An `https` page cannot call an `http` gateway (browser rule, not tested here): use the `https://` Render URL. |

## Checklist

- [ ] Upstash DB created, `rediss://` URL copied, region near Render
- [ ] `scripts/predeploy_check.sh` passed before the push
- [ ] Render Blueprint live, `/health` ok, `/status` says `redis`
- [ ] `scripts/smoke.sh $GW` passes
- [ ] Public request served by a mock
- [ ] `scripts/postdeploy_check.sh $GW $UI` all PASS
- [ ] Vercel live with `VITE_GATEWAY_URL`, `ALLOWED_ORIGINS` updated, UI shows LIVE
