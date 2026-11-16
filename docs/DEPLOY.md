# Deploying: Upstash Redis → Render (gateway) → Vercel (frontend)

Do the three steps **in this order**: the gateway needs the Redis URL, and the frontend needs
the gateway URL. Dashboard button names change from time to time; if one is worded slightly
differently, look for the closest match.

Nothing in this guide puts a secret in git. Secrets are pasted into each provider's dashboard only.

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
   you will choose in step 2** (same continent at least). Every request does several Redis calls,
   and the gateway gives each one only `REDIS_TIMEOUT_S` (0.25 s by default) before falling back
   to memory.
4. Leave TLS enabled. Click **Create**.
5. On the database page, find the **Redis / TCP connection string** that starts with `rediss://`
   (two s = TLS). Copy it. That is your `REDIS_URL`.
   Do not use the REST URL/token — this gateway speaks the Redis protocol.
6. Check the free tier's command limit on the database page. The control-room UI polls
   `/status` every 2 s per open browser tab, and each poll reads several keys, so a tab left open
   all day uses Redis commands even with no chat traffic.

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
   `TRUST_PROXY_HEADERS=true` (Render's proxy sets `X-Forwarded-For`, so per-IP limits see the
   real client IP), `REDIS_TIMEOUT_S=0.25`.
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
If `state_backend` says `memory` and the logs show `REDIS UNREACHABLE`, the URL is wrong or the
Redis region is too far for the timeout. Raise `REDIS_TIMEOUT_S` in Render (e.g. 1.0) and redeploy,
or recreate the Upstash database in a closer region.

---

## 3. Vercel (the control-room frontend)

1. Go to https://vercel.com/new → **Import** this GitHub repository.
2. **Root Directory: `frontend`** (click Edit next to it). Framework preset: **Vite**
   (also set by `frontend/vercel.json`).
3. **Environment Variables**: add `VITE_GATEWAY_URL` = your Render URL (no trailing slash).
   Nothing else. Never add a key or token here: every `VITE_` variable ends up in the public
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

## Checklist

- [ ] Upstash DB created, `rediss://` URL copied, region near Render
- [ ] Render Blueprint live, `/health` ok, `/status` says `redis`
- [ ] `scripts/smoke.sh $GW` passes
- [ ] Public request served by a mock
- [ ] Vercel live with `VITE_GATEWAY_URL`, `ALLOWED_ORIGINS` updated, UI shows LIVE
