# Fault-injection experiments

Full machine-written record: `docs/results/experiments.md` and `.json` (git `56e9eba`, label *simulated, mock providers, local machine*).
Run again: `python -m experiments.run && python scripts/build_experiments_doc.py`. Each experiment's **expected** result is written in `experiments/run.py` before the run; the verdict is computed, not chosen.

| experiment | hypothesis in one line | verdict |
|---|---|---|
| `redis_killed` | With Redis gone, the gateway keeps answering by falling back to in-memory state. | **matched** |
| `hedging` | A backup call after 50 ms cuts tail latency when 1 in 3 calls to the primary takes 400 ms. | **matched** |
| `429_storm` | A 429 parks the provider in a per-provider cooldown (Retry-After, else 10 s) after ONE call, so it receives about one call per cooldown window; the breaker takes no part and stays closed; users keep getting answers from the backup. | **matched** |
| `all_down` | Callers get a clean 503 (not a hang) while down, and service resumes within about one breaker-open window after recovery. | **matched** |
| `midstream_break` | Once bytes are sent the gateway cannot fail over; it ends the stream with an explicit error event and never replays a second answer. | **matched** |
| `bad_canary` | A prompt that always breaks JSON is rolled back soon after both variants reach min_samples; identical variants almost never are. | **matched** |
| `retry_storm` | Without a budget, 3 retries multiply load on a failing provider by about 4x; a 20% budget caps amplification near 1.2x. | **matched** |
| `cache_wrong_hit` | Raising the threshold lowers wrong hits (and savings) monotonically. | **matched** |

## The 429 storm: diagnosis (a wrong hypothesis, not a bug)
**First version** (git `38f1399`, saved in that commit's `docs/results/experiments.json`): hypothesis "after a few 429s the breaker stops traffic to the limited provider"; it compared breaker on vs off. Result: **1 call to the limited provider in both cases**, verdict *did NOT match*.

**Question:** gateway bug (Retry-After handling, retry budget, breaker, skip logic) or wrong hypothesis?

**Evidence:**
- Code path: `core/health.py` `HealthGate.record` handles a 429 by writing `cooldown:<provider>` and **returning before the breaker is touched**; `skip_reason` checks the cooldown first. So 429s never reach the breaker by design.
- Trace of the request that hit the 429 (`tests/test_429_cooldown.py`): attempts `[rate_limited, ok]`; every later request: `[skipped_cooldown, ok]`. Breaker state after: `closed`, window size 0.
- Retry budget: 429s are not retried (not in `RETRYABLE`), so the budget is not involved.
- Re-run below: with Retry-After 0.25 s and 60 requests spread over ~1.71 s, the provider got 7 calls (about one per window), outcomes `{'skipped_cooldown': 44, 'rate_limited': 6}`; default cooldown (10 s): 1 call for 60 requests; breaker `closed` with window size 0 in both runs; all requests answered.

**Conclusion:** the gateway behaves as designed; the hypothesis named the wrong mechanism. No gateway change. The experiment was rewritten around the cooldown. Note the new verdict ("matched") is for a hypothesis written *after* seeing the first result, so it confirms the mechanism, it does not count as a successful prediction.

## What we learned
- **Redis killed:** 30/30 requests still succeeded with Redis dead; `state_backend` flipped to `memory`. What memory fallback loses: `docs/RELIABILITY-GUARANTEES.md`.
- **Hedging:** p95 404.8 ms without, 54.5 ms with a 50 ms hedge; upstream calls 40 vs 53 (the price). The delay is a mock we configured: this shows the mechanism, not a real tail.
- **All providers down:** only [503] with `all_providers_down` while down; first success 537 ms after repair (breaker_open_s 0.5 s).
- **Mid-stream break:** 5/20 streams interrupted before the breaker learned; 15 completed via the backup; 0 had a duplicate answer.
- **Bad canary:** rollback after request 23 / 50 / 84 for min_samples 10 / 20 / 40. **Peeking:** 53 of 200 identical variants wrongly rolled back at alpha 0.05, 1 at 0.001 (the default now).
- **Retry storm:** amplification 4.0x without a retry budget, 1.39x with 20%.
- **Cache wrong hits (trigram embedder):** near-misses wrongly served 25/30 / 16/30 / 6/30 / 1/30 at thresholds 0.7 / 0.8 / 0.9 / 0.95; paraphrase hits at 0.95: 0/30.

## Limits
Single process, mocks, one machine, small samples. Real providers fail in correlated, messier ways. Nothing here is an uptime or latency claim about real providers.
