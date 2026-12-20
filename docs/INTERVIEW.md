# Explaining this project

## 60 seconds

I built an observability and reliability layer for LLM agents. Calls go through a gateway that fails
over between providers with a circuit breaker, retries within a budget, hedging and load shedding.
Every call is traced as part of a multi-step *run*, so when an agent fails I can point at the first
step that went wrong, separating what I *observed* from what I only *infer*, with evidence and a
confidence. A failed run exports to a regression candidate that a human labels before it joins the
eval set. On top of that there is a cost-aware router, a cache, prompt canaries with automatic
rollback, and guardrails. Everything I measured is simulated with mock providers, and the repo says so
everywhere; where an idea did not work (a hashing-based semantic cache, peeking at a canary after
every request) the experiment results say that too.

## 3 minutes

**Problem.** An agent is 5-30 dependent model calls. One outage, a 429 storm, a stream that dies
halfway, or a prompt change that quietly breaks JSON can sink the run, and ordinary logs show unrelated requests.

**Keeping calls alive.** Ordered providers, a breaker per provider (ratio over a count window,
half-open probes), retries with backoff, a retry budget so retries cannot multiply load, hedged backup
calls for slow providers, and a per-provider concurrency limit that sheds load. State is in Redis with
atomic Lua scripts and an in-memory twin so the service keeps answering if Redis dies; I documented
what is lost in that mode and verified it with two real processes sharing a Redis.

**Streaming.** Failover only before the first chunk. After that the gateway cannot take the bytes back,
so it ends the stream with an explicit interruption event rather than restarting and duplicating text.
Client disconnects cancel the upstream call.

**Seeing the run.** Requests carry `x-run-id` and `x-step`. Traces redact prompts (hash plus a short
snippet). The forensics module finds the first observed failure, then lists inferred causes marked as
hypotheses. I also built a sandboxed demo agent and a 24-task bench: with protections on, a provider
outage goes from 0% to 99% pass in the simulation. The same table shows a case the gateway cannot fix:
a provider that returns HTTP 200 with junk.

**Evidence over claims.** Deterministic scorers are separate from an LLM judge; reports use bootstrap
intervals and paired tests; mutation testing of the breaker, limiter and failover loop took them from 79% to 97% killed mutants. Fault
experiments state the hypothesis first. One was wrong (a 429 is handled by the cooldown, not the
breaker) and one exposed a flaw in my design (peeking inflated false canary rollbacks to about a
quarter, so I tightened the default).

**Safety.** Public callers reach mocks only; keys stay in server env; trace endpoints are tenant-isolated.

**Honest limits.** Labels are drafts, routing evidence is synthetic, nothing ran against real
providers, Docker/nginx/Grafana configs are syntax-checked only.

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
directly (a cooldown) instead of guessing with the breaker. An experiment I expected to show the breaker
handling a 429 storm instead showed the cooldown doing it after one call (`docs/EXPERIMENTS.md`).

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
Fixed window: count requests per clock minute, one Redis `INCR` each. Weakness: a client can send the
full limit at 00:59 and again at 01:00. We started there and later replaced it with a sliding window
(a Redis Lua script with an in-memory twin; `tests/test_atomic.py::test_sliding_window_blocks_the_0059_0100_burst`),
at the cost of storing one timestamp per request inside the window.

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

## More questions for the platform half

**11. How do you tell an observed failure from a root cause?** The trace shows what happened at step N (a 503, invalid JSON, a tool error): that is a fact with evidence. The cause ("provider outage", "prompt change") is a hypothesis built from patterns; we store it as `inferred`, never `confirmed`, with a confidence and the evidence it rests on.

**12. Why not fail over mid-stream?** The client already received bytes. Replaying from another provider would duplicate or contradict them. The honest options are to send an explicit error event or buffer the whole response (losing streaming). We chose the explicit event and let callers retry.

**13. Why is a semantic cache dangerous?** A wrong hit returns a confident wrong answer with no error. On our 60 pairs no threshold made a char-hash embedder safe, and a real embedder still reused ~13% of near-misses at 0.9. It is off by default.

**14. What is the peeking problem in your canary?** Testing after every request gives many chances to see a spurious difference. At alpha 0.05, 53 of 200 identical variants rolled back. A stricter boundary (0.001) cut that to 1. A proper sequential test would be better.

**15. What does a guardrail regex not do?** It misses paraphrases, typos, other languages and encodings (21 of 32 attacks in our set were detected; the misses are listed). Real defence is least privilege for tools; detection is a seatbelt.

**16. What changes with two replicas?** Breaker, rate limit, budgets are shared through Redis; cache, retry budgets and rollout stats are per replica. If Redis dies limits multiply by the replica count.

**17. How would you rebuild the breaker from memory?** See `docs/LEARNING-ROADMAP.md`, step 1: a pure function `(window, now) -> state`, then the half-open probe counter, then tests with a fake clock.
