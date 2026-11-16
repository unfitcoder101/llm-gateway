# Explaining this project

## 60 seconds

I built a small gateway that sits between an app and LLM providers. The app sends one
OpenAI-style request; the gateway tries Groq, then Gemini, then mock providers, and tells you who
answered in an `x-served-by` header. If a provider keeps failing, a circuit breaker stops sending it
traffic for 30 seconds, then lets a few test calls through to see if it has recovered. The state is
kept in Redis so several copies of the gateway agree, and if Redis dies the gateway keeps working
from memory. There's a public demo where anyone can break the *mock* providers on purpose and watch
traffic move — but nobody can reach the paid providers without a secret key.

## 3 minutes

**Problem.** LLM APIs fail in different ways: timeouts, 5xx errors, rate limits (429), and bad
credentials (401/403). An app calling one provider directly goes down with it.

**Request path.** Every request needs three headers (tenant, feature, request id) so it can be traced.
Then: per-IP rate limit, size limits, a daily cap, and a check for the gateway key that decides
whether real providers are allowed. The failover loop tries providers in order.

**Error handling is per error type.** Timeouts and 5xx get one retry with exponential backoff plus
random jitter, then we move on. A 429 means "slow down", so we skip that provider until its
`Retry-After` time. A 401/403 means *our key is wrong*, so we stop and return a clear error instead of
quietly using another provider — otherwise nobody would notice the broken key.

**Circuit breaker.** Each provider keeps its last 10 results. Once there are at least 5 and half or
more are failures, the breaker opens and the provider is skipped for 30 s. Then it goes half-open:
up to 3 probe calls; the first success closes it, a failure re-opens it. The breaker code has no I/O —
it takes the time as an argument — so it's easy to test and to store in Redis.

**State.** Breakers, cooldowns, chaos switches and rate-limit counters live in Redis with a 0.25 s
timeout. If Redis fails we log loudly, switch to memory, count it in `redis_fallback_total`, ping Redis
in the background and switch back when it answers.

**Observability.** Prometheus metrics: latency histogram, requests by status (for error rate),
failovers, breaker state, Redis fallback. `/status` feeds a control-room UI.

**Safety.** Keys only in server env vars. Public traffic and public chaos are mock-only.

**Honest limits.** One shared key, no streaming, fixed-window rate limit, best-effort shared state.

## 10 likely questions

**1. What exactly opens the breaker?**
At least 5 results in the last 10 calls, and 50 % or more of them failed. Successes count toward the 5.
So 1 success + 4 failures opens it (80 %), but 4 failures alone don't (only 4 samples).
Retries count as separate calls.

**2. Why have a minimum of 5 samples?**
Without it, the very first failure would be 100 % failures and open the breaker. The minimum stops
one unlucky call from taking a provider out.

**3. Why don't you fail over on 401/403?**
Those mean our credentials are wrong, not that the provider is down. Failing over would hide the
problem: users get answers, but from the wrong (maybe more expensive) provider, and the broken key is
never fixed. So the gateway returns 502 `provider_auth_error` and logs an error.

**4. Why doesn't a 429 count as a breaker failure?**
A 429 is the provider saying "you're sending too much", with a time to wait. We respect that time
directly (a cooldown) instead of guessing with the breaker.

**5. Why fall back to memory when Redis is down, instead of failing?**
Redis is there to *share* state, not to serve answers. Losing it should make us less coordinated, not
unavailable. The trade-off is **split brain**: while Redis is down, each gateway copy has its own
breakers and counters, so they can disagree (one thinks mock-a is broken, another doesn't), and rate
limits become per instance. When Redis returns we use Redis again and drop the memory copy.

**6. Why not try Redis on every call while it's down?**
Every call would wait for the timeout first, adding latency to every request. Instead one background
task pings Redis every 2 s.

**7. Why isn't the tenant a Prometheus label?**
Each distinct label value creates a new time series. Tenant names are unbounded (anyone can send any
string), so they could blow up Prometheus memory, and they'd leak customer names into dashboards.
Labels here are provider names and HTTP status only — small, fixed sets.

**8. Fixed window vs sliding window rate limit?**
Fixed window: count requests per clock minute — one Redis `INCR` per request, simple. Weakness: a
client can send the full limit at 00:59 and again at 01:00 (twice the limit in two seconds). A sliding
window or token bucket smooths that, at the cost of more state per client. For a demo, fixed is enough.

**9. Why is public chaos mock-only?**
Chaos on a real provider changes how the gateway treats it for everyone (it can open its breaker),
which is a denial-of-service lever. And real calls cost money. So anyone can break the mocks; real
providers need `x-chaos-token`, which isn't an allowed CORS header, so a web page can't even send it.

**10. How do you know failover works, and how fast is it?**
Tests: unit tests for the breaker and failover with a fake clock, an end-to-end test that breaks a
mock and checks `x-served-by` changes and that the breaker closes again after recovery, and two tests
against a real Redis (shared state across two instances; kill Redis and keep serving). For speed,
`scripts/load_test.py` measures one failover time and p50/p95 on my machine — those numbers are
simulated (mock providers, local machine), and I'd only quote what that script actually printed.

---

*Glossary.* **Backoff** — waiting longer between retries. **Jitter** — adding a random amount to that
wait so many clients don't retry at the same instant. **Circuit breaker** — stops calling something that
keeps failing, then tests it carefully before trusting it again. **Split brain** — two copies of a system
holding different versions of the truth.
