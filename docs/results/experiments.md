# Experiments (simulated, mock providers, local machine)

git `38129b5` · command `python -m experiments.run` · raw data: `docs/results/experiments.json`.

Each experiment: hypothesis, injected fault, what we expected (written before running), what was measured, and an automatic verdict. All faults are simulated; latencies are from this machine and are not provider measurements.

## Redis killed mid-traffic (`redis_killed`)

- **Hypothesis:** With Redis gone, the gateway keeps answering by falling back to in-memory state.
- **Fault:** redis-server process terminated between two bursts of 30 requests.
- **Expected:** All 60 requests succeed; state_backend flips to memory; the dead phase may show one slow request (Redis timeout 0.1 s).
- **Measured:** `{"phases": {"redis_up": {"requests": 30, "ok": 30, "p50_ms": 1.3, "max_ms": 4.2}, "redis_dead": {"requests": 30, "ok": 30, "p50_ms": 0.3, "max_ms": 0.5}}, "state_backend_after": "memory", "all_ok": true}`
- **Verdict:** matched
- **Note:** Rate-limit counters, breaker state and idempotency records fall back to per-process memory (see docs/RELIABILITY-GUARANTEES.md for what is lost). With one replica nothing visible changes; with several, limits become per replica.

## Slow provider with and without hedging (`hedging`)

- **Hypothesis:** A backup call after 50 ms cuts tail latency when 1 in 3 calls to the primary takes 400 ms.
- **Fault:** Primary adds 400 ms to every third call; hedge budget generous.
- **Expected:** p95 drops from ~400 ms to ~60 ms with hedging; upstream calls rise (the cost).
- **Measured:** `{"no_hedging": {"p50_ms": 2.4, "p95_ms": 405.0, "max_ms": 405.1, "upstream_calls": 40, "requests": 40}, "hedging_50ms": {"p50_ms": 2.0, "p95_ms": 54.3, "max_ms": 54.5, "upstream_calls": 53, "requests": 40}}`
- **Verdict:** matched
- **Note:** Hedging is paid for with extra upstream calls (see upstream_calls); the hedge budget limits it.

## 429 storm from one provider (`429_storm`)

- **Hypothesis:** After a few 429s the breaker stops sending traffic to the limited provider while users still get answers.
- **Fault:** Primary returns 429 on every call.
- **Expected:** All requests succeed via the backup either way; with the breaker the limited provider receives far fewer calls.
- **Measured:** `{"breaker_disabled": {"requests": 60, "ok": 60, "calls_to_rate_limited_provider": 1, "calls_to_healthy_provider": 60}, "breaker_enabled": {"requests": 60, "ok": 60, "calls_to_rate_limited_provider": 1, "calls_to_healthy_provider": 60}}`
- **Verdict:** did NOT match
- **Note:** The hypothesis named the wrong mechanism. A 429 parks the provider (rate-limit cooldown) after the FIRST call, so only 1 call reached it with or without the breaker. The breaker is not what protects a rate-limited provider; the cooldown is.

## All providers down, then back (`all_down`)

- **Hypothesis:** Callers get a clean 503 (not a hang) while down, and service resumes within about one breaker-open window after recovery.
- **Fault:** Both providers raise 503; later both are repaired. breaker_open_s = 0.5.
- **Expected:** Only 503s while down; first 200 within ~0.5-1 s of repair.
- **Measured:** `{"status_codes_while_down": [503], "error_type": "all_providers_down", "recovered_after_ms": 542, "breaker_open_s_configured": 0.5}`
- **Verdict:** matched

## Provider breaks in the middle of a stream (`midstream_break`)

- **Hypothesis:** Once bytes are sent the gateway cannot fail over; it ends the stream with an explicit error event and never replays a second answer.
- **Fault:** Primary mock breaks after 2 chunks (chaos mode 'break'); streams issued while its breaker is still closed.
- **Expected:** Some streams are interrupted (the first few); none contain a duplicate answer; after the breaker opens, streams complete via the backup.
- **Measured:** `{"streams": 20, "interrupted": 5, "completed_normally": 15, "streams_with_duplicate_answer": 0}`
- **Verdict:** matched
- **Note:** The interrupted streams are the ones issued before the breaker learned the primary was broken: failover is impossible after the first chunk, by design (docs/STREAMING.md).

## Bad prompt canary, and the false-rollback rate (`bad_canary`)

- **Hypothesis:** A prompt that always breaks JSON is rolled back soon after both variants reach min_samples; identical variants almost never are.
- **Fault:** Candidate prompt v2 returns prose when JSON was requested (mock). Control: 200 simulated experiments with equal 90% ok rates.
- **Expected:** Rollback shortly after ~2 x min_samples requests. Control: with the naive alpha 0.05 and a check after every request, false rollbacks exceed 5% (peeking); with alpha 0.001 (the default after this finding) they are about 0.
- **Measured:** `{"min_samples_10": {"rolled_back_after_request": 23, "candidate_requests_before_rollback": 13}, "min_samples_20": {"rolled_back_after_request": 50, "candidate_requests_before_rollback": 30}, "min_samples_40": {"rolled_back_after_request": 84, "candidate_requests_before_rollback": 44}, "false_rollbacks_of_200_identical_variants_alpha_0.05": 53, "false_rollbacks_of_200_identical_variants_alpha_0.001": 1}`
- **Verdict:** matched
- **Note:** FINDING: with alpha 0.05 and a check after every request, about a quarter of identical variants were rolled back (peeking). The default prompt_alpha was changed to 0.001 (a Haybittle-Peto style interim boundary) as a result; the second control row shows the effect. Still not a full sequential test.

## Retry storm with and without a retry budget (`retry_storm`)

- **Hypothesis:** Without a budget, 3 retries multiply load on a failing provider by about 4x; a 20% budget caps amplification near 1.2x.
- **Fault:** Single provider fails every call; retries_per_provider = 3.
- **Expected:** amplification ~4.0 without budget, ~1.2-1.5 with.
- **Measured:** `{"no_retry_budget": {"requests": 100, "upstream_calls": 400, "amplification": 4.0}, "retry_budget_0.2": {"requests": 100, "upstream_calls": 139, "amplification": 1.39}}`
- **Verdict:** matched

## Semantic cache wrong hits vs threshold (through the gateway) (`cache_wrong_hit`)

- **Hypothesis:** Raising the threshold lowers wrong hits (and savings) monotonically.
- **Fault:** 30 near-miss and 30 paraphrase pairs sent through a gateway with CACHE_SEMANTIC=true and the trigram embedder.
- **Expected:** Wrong hits fall as the threshold rises; at 0.7 the majority of near-misses are wrongly served.
- **Measured:** `{"threshold_0.7": {"wrong_hits": "25/30", "paraphrase_hits": "10/30", "embedder": "trigram-hash"}, "threshold_0.8": {"wrong_hits": "16/30", "paraphrase_hits": "4/30", "embedder": "trigram-hash"}, "threshold_0.9": {"wrong_hits": "6/30", "paraphrase_hits": "0/30", "embedder": "trigram-hash"}, "threshold_0.95": {"wrong_hits": "1/30", "paraphrase_hits": "0/30", "embedder": "trigram-hash"}}`
- **Verdict:** matched
