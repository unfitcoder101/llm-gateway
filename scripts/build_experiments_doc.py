"""Write docs/EXPERIMENTS.md from docs/results/experiments.json (numbers are read, never typed).

    python -m experiments.run && python scripts/build_experiments_doc.py
"""
import json
from pathlib import Path

d = json.loads(Path("docs/results/experiments.json").read_text())
r = d["results"]


def m(k):
    return r[k]["measured"]


s429 = m("429_storm")
doc = f"""# Fault-injection experiments

Full machine-written record: `docs/results/experiments.md` and `.json` (git `{d['git_sha']}`, label *simulated, mock providers, local machine*).
Run again: `python -m experiments.run && python scripts/build_experiments_doc.py`. Each experiment's **expected** result is written in `experiments/run.py` before the run; the verdict is computed, not chosen.

| experiment | hypothesis in one line | verdict |
|---|---|---|
""" + "\n".join(f"| `{k}` | {v['hypothesis']} | **{v['verdict']}** |" for k, v in r.items()) + f"""

## The 429 storm: diagnosis (a wrong hypothesis, not a bug)
**First version** (git `38f1399`, saved in that commit's `docs/results/experiments.json`): hypothesis "after a few 429s the breaker stops traffic to the limited provider"; it compared breaker on vs off. Result: **1 call to the limited provider in both cases**, verdict *did NOT match*.

**Question:** gateway bug (Retry-After handling, retry budget, breaker, skip logic) or wrong hypothesis?

**Evidence:**
- Code path: `core/health.py` `HealthGate.record` handles a 429 by writing `cooldown:<provider>` and **returning before the breaker is touched**; `skip_reason` checks the cooldown first. So 429s never reach the breaker by design.
- Trace of the request that hit the 429 (`tests/test_429_cooldown.py`): attempts `[rate_limited, ok]`; every later request: `[skipped_cooldown, ok]`. Breaker state after: `closed`, window size 0.
- Retry budget: 429s are not retried (not in `RETRYABLE`), so the budget is not involved.
- Re-run below: with Retry-After 0.25 s and 60 requests spread over ~{s429['retry_after_0.25s']['seconds']} s, the provider got {s429['retry_after_0.25s']['calls_to_rate_limited_provider']} calls (about one per window), outcomes `{s429['retry_after_0.25s']['mock_a_attempt_outcomes_in_last_50']}`; default cooldown (10 s): {s429['default_cooldown_10s']['calls_to_rate_limited_provider']} call for 60 requests; breaker `{s429['default_cooldown_10s']['breaker_after']}` with window size {s429['default_cooldown_10s']['breaker_window_size']} in both runs; all requests answered.

**Conclusion:** the gateway behaves as designed; the hypothesis named the wrong mechanism. No gateway change. The experiment was rewritten around the cooldown. Note the new verdict ("matched") is for a hypothesis written *after* seeing the first result, so it confirms the mechanism, it does not count as a successful prediction.

## What we learned
- **Redis killed:** {m('redis_killed')['phases']['redis_dead']['ok']}/{m('redis_killed')['phases']['redis_dead']['requests']} requests still succeeded with Redis dead; `state_backend` flipped to `{m('redis_killed')['state_backend_after']}`. What memory fallback loses: `docs/RELIABILITY-GUARANTEES.md`.
- **Hedging:** p95 {m('hedging')['no_hedging']['p95_ms']} ms without, {m('hedging')['hedging_50ms']['p95_ms']} ms with a 50 ms hedge; upstream calls {m('hedging')['no_hedging']['upstream_calls']} vs {m('hedging')['hedging_50ms']['upstream_calls']} (the price). The delay is a mock we configured: this shows the mechanism, not a real tail.
- **All providers down:** only {m('all_down')['status_codes_while_down']} with `{m('all_down')['error_type']}` while down; first success {m('all_down')['recovered_after_ms']} ms after repair (breaker_open_s 0.5 s).
- **Mid-stream break:** {m('midstream_break')['interrupted']}/{m('midstream_break')['streams']} streams interrupted before the breaker learned; {m('midstream_break')['completed_normally']} completed via the backup; {m('midstream_break')['streams_with_duplicate_answer']} had a duplicate answer.
- **Bad canary:** rollback after request {m('bad_canary')['min_samples_10']['rolled_back_after_request']} / {m('bad_canary')['min_samples_20']['rolled_back_after_request']} / {m('bad_canary')['min_samples_40']['rolled_back_after_request']} for min_samples 10 / 20 / 40. **Peeking:** {m('bad_canary')['false_rollbacks_of_200_identical_variants_alpha_0.05']} of 200 identical variants wrongly rolled back at alpha 0.05, {m('bad_canary')['false_rollbacks_of_200_identical_variants_alpha_0.001']} at 0.001 (the default now).
- **Retry storm:** amplification {m('retry_storm')['no_retry_budget']['amplification']}x without a retry budget, {m('retry_storm')['retry_budget_0.2']['amplification']}x with 20%.
- **Cache wrong hits (trigram embedder):** near-misses wrongly served {m('cache_wrong_hit')['threshold_0.7']['wrong_hits']} / {m('cache_wrong_hit')['threshold_0.8']['wrong_hits']} / {m('cache_wrong_hit')['threshold_0.9']['wrong_hits']} / {m('cache_wrong_hit')['threshold_0.95']['wrong_hits']} at thresholds 0.7 / 0.8 / 0.9 / 0.95; paraphrase hits at 0.95: {m('cache_wrong_hit')['threshold_0.95']['paraphrase_hits']}.

## Limits
Single process, mocks, one machine, small samples. Real providers fail in correlated, messier ways. Nothing here is an uptime or latency claim about real providers.
"""
Path("docs/EXPERIMENTS.md").write_text(doc)
print("wrote docs/EXPERIMENTS.md")
