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
