# Runbook

Each entry: what you see → how to confirm → what to do. Replace `$GW` with
`http://localhost:8000` or your Render URL. Logs: `docker compose logs -f gateway` locally,
the **Logs** tab on Render.

Redis keys used by the gateway (handy with `redis-cli` or the Upstash console):
`breaker:<provider>`, `cooldown:<provider>`, `chaos:<provider>`,
`rl:chat:<ip>:<minute>`, `rl:chaos:<ip>:<minute>`, `cap:<utc-day-number>`.

---

## All providers down → 503

**Symptom:** chat returns `503` with `"type":"all_providers_down"`; the UI says "Every provider failed…".

**Confirm:**
```bash
curl -s $GW/status | python3 -c "import json,sys; [print(p['name'], p['breaker'], p['chaos'], p['cooldown_left_s']) for p in json.load(sys.stdin)['providers']]"
```
Log line: `all providers down request_id=... attempts=[...]` — the attempts show each provider's outcome
(`server_error`, `timeout`, `skipped_breaker_open`, `skipped_cooldown`).

**Fix:**
- Chaos left on? `curl -X POST "$GW/chaos/mock-a?mode=ok"` (and `mock-b`).
- Public callers only reach mocks: if both mocks are broken, public traffic gets 503 even when Groq is fine.
- Real provider outage: nothing to fix locally; breakers will probe again after 30 s.

## Breaker stuck open

**Symptom:** a provider shows `OPEN` for longer than expected, or flips OPEN → HALF-OPEN → OPEN.

**Confirm:** `/status` → `breaker`, `cooldown_left_s`, `chaos`. Each re-open restarts the 30 s timer;
a half-open probe that fails re-opens it.

**Fix:**
- Chaos still `fail`/`slow` on it → set `ok`. The breaker closes after its cooldown **and** one
  successful probe (a request has to arrive to probe it).
- Provider genuinely down → wait; that's the breaker doing its job.
- Need to force-close (e.g. after fixing a config): delete its state.
  `redis-cli DEL breaker:mock-a` (compose: `docker compose exec redis redis-cli DEL breaker:mock-a`).
  If Redis is not used, restart the gateway.

## Redis unreachable warning

**Symptom:** log line
`REDIS UNREACHABLE (ConnectionError: ...) - using in-memory state; instances no longer share breaker/chaos state until Redis is back`;
`/status` shows `"state_backend": "memory"`; the UI strip shows MEMORY.

**Confirm:**
```bash
curl -s $GW/metrics | grep -E '^redis_(up|fallback_total)'    # redis_up 0.0, fallback counter rising
```
**Fix:** start Redis / fix `REDIS_URL` (Upstash URL must start with `rediss://`). The gateway pings
every `REDIS_RETRY_S` (2 s) and logs `REDIS BACK - shared state restored` by itself — no restart.
If it flaps on Render + Upstash, the region is too far for `REDIS_TIMEOUT_S` (1.0 s) or `REDIS_CONNECT_TIMEOUT_S` (5.0 s): raise it, or recreate the database nearer.
`REDIS COMMAND REJECTED` in the logs means Redis answered with an error (not an outage): see `redis_command_errors_total` and docs/DEPLOY.md.
State written to memory during the outage is discarded when Redis returns.

## 429 daily cap reached

**Symptom:** `429` with `"type":"daily_cap_reached"` and `Retry-After` = seconds to UTC midnight.
(`"type":"rate_limited"` is the per-IP minute limit instead.)

**Confirm:** `curl -s $GW/status | python3 -c "import json,sys; print(json.load(sys.stdin)['usage'])"`

**Fix:** it resets at 00:00 UTC. To raise it, set `DAILY_CAP` and redeploy. To reset today's
counter on purpose: `redis-cli --scan --pattern 'cap:*'` then `redis-cli DEL cap:<number>`.
Being hit by one abusive IP? Check `TRUST_PROXY_HEADERS` is `true` on Render (otherwise every
visitor shares the proxy's IP) and `false` anywhere without a trusted proxy.

## 401 / 403 from a provider

**Symptom:** chat returns `502` with `"type":"provider_auth_error"`, message
`provider 'groq' rejected the gateway's credentials (401); not failing over. Check its API key.`

**Confirm:** log line `provider auth error provider=groq status=401 request_id=...`.
This is deliberate: the gateway does **not** fail over on 401/403, so a bad key is noticed.

**Fix:** set the correct `GROQ_API_KEY` / `GEMINI_API_KEY` (local `.env` or Render → Environment)
and restart/redeploy. To keep serving meanwhile, remove that provider from `PROVIDER_ORDER`.

## Render cold start

**Symptom:** first request after idle time is very slow or times out; the UI shows the red
"Gateway unreachable" banner, then recovers on its own.

**Confirm:** `curl -s -w '\n%{time_total}s\n' $GW/health` — slow the first time, fast after.
Render's Logs tab shows the container starting.

**Fix:** expected on the free tier. Hit `/health` before a demo. In-memory request log is empty
after a cold start; Redis-held state (breakers, chaos, counters) is kept.

## CORS errors in the browser console

**Symptom:** "blocked by CORS policy" in DevTools; UI says unreachable but `curl $GW/health` works.

**Fix:** `ALLOWED_ORIGINS` must contain the exact UI origin (scheme + host, no trailing slash),
e.g. `https://llm-gateway-ui.vercel.app`. Vercel preview URLs differ from production.
