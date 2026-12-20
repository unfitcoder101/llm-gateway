# Fault-injection experiments

Full machine-written record: `docs/results/experiments.md` and `.json` (git `38129b5`, label *simulated, mock providers, local machine*).
Run them again: `python -m experiments.run`. Each experiment's **expected** result was written in `experiments/run.py` before it was run; the verdict is computed, not chosen.

| experiment | hypothesis in one line | verdict |
|---|---|---|
| `redis_killed` | With Redis gone, the gateway keeps answering by falling back to in-memory state. | **matched** |
| `hedging` | A backup call after 50 ms cuts tail latency when 1 in 3 calls to the primary takes 400 ms. | **matched** |
| `429_storm` | After a few 429s the breaker stops sending traffic to the limited provider while users still get answers. | **did NOT match** |
| `all_down` | Callers get a clean 503 (not a hang) while down, and service resumes within about one breaker-open window after recovery. | **matched** |
| `midstream_break` | Once bytes are sent the gateway cannot fail over; it ends the stream with an explicit error event and never replays a second answer. | **matched** |
| `bad_canary` | A prompt that always breaks JSON is rolled back soon after both variants reach min_samples; identical variants almost never are. | **matched** |
| `retry_storm` | Without a budget, 3 retries multiply load on a failing provider by about 4x; a 20% budget caps amplification near 1.2x. | **matched** |
| `cache_wrong_hit` | Raising the threshold lowers wrong hits (and savings) monotonically. | **matched** |

## What we learned

- **Redis killed:** 30/30 requests still succeeded with Redis dead; `state_backend` flipped to `memory`. The cost is what memory fallback loses (shared limits, shared breaker state across replicas): `docs/RELIABILITY-GUARANTEES.md`.
- **Hedging:** p95 405.0 ms without, 54.3 ms with a 50 ms hedge; upstream calls 40 vs 53 (the price). The latencies come from a mock whose delay we configured, so this shows the mechanism, not a real tail.
- **429 storm: the hypothesis was wrong.** The breaker made no difference (1 call to the limited provider either way) because a 429 parks the provider in a cooldown immediately. Kept as a mismatch on purpose.
- **All providers down:** only [503] with error type `all_providers_down` while down; first success 542 ms after repair (breaker_open_s configured 0.5 s).
- **Mid-stream break:** 5 of 20 streams were interrupted before the breaker learned; 15 completed via the backup; 0 had a duplicate answer.
- **Bad canary:** rollback after request 23 / 50 / 84 for min_samples 10 / 20 / 40. **Peeking finding:** 53 of 200 *identical* variants were wrongly rolled back at alpha 0.05 (checking after every request); 1 at alpha 0.001. The default alpha was changed to 0.001 because of this.
- **Retry storm:** amplification 4.0x without a retry budget, 1.39x with a 20% budget.
- **Cache wrong hits (trigram embedder, through the gateway):** near-misses wrongly served 25/30 at 0.7, 16/30 at 0.8, 6/30 at 0.9, 1/30 at 0.95, while paraphrase hits fall to 0/30: no useful threshold exists for this embedder.

## Limits
Single process, mocks, one machine, small samples, no concurrency stress beyond what is stated in each experiment. Real providers fail in correlated, messier ways. Nothing here is an uptime or latency claim about real providers.
