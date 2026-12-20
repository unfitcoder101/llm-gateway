# ADR 0008: Invalid output is a provider failure, but does not trip the breaker by default

**Status:** accepted.

## Context
A provider can answer HTTP 200 with a reply that breaks what the caller asked for (invalid JSON, wrong schema). Before this ADR the gateway could not see it (bench scenario `bad_json`: 0% pass with or without protections).

## Decision
1. A request declares a contract with `response_format` (`json_object` / `json_schema`) or `x-expect: json`.
2. The reply is validated inside the call (`core/contract.py`). Invalid -> the attempt outcome is `bad_output` (detail = the violation), routing moves to the **next** provider immediately. No same-provider retry (a retry would spend the retry budget on a call that is not an outage), each provider is tried at most once per request (no loops).
3. Hedged calls are validated too: a hedge that answers first but is invalid loses.
4. If every provider that answered was invalid: HTTP 502 `bad_output` with the attempts. Invalid answers are never cached.
5. **Breaker:** `bad_output` does **not** count toward the breaker by default (`BAD_OUTPUT_COUNTS_TOWARD_BREAKER=false`). It is also not recorded as a success.
6. Streaming replies cannot be validated before the first byte (commit point); the response says `x-contract: unvalidated-stream`.

## The tradeoff behind (5)
- *A provider that is down* should be skipped for everyone: the breaker exists for availability.
- *A model that is sometimes wrong* is a quality problem tied to a specific request: the prompt, the contract, the task. If it trips the breaker, one badly written prompt takes the provider offline for all traffic, including requests with no contract. `tests/test_bad_output.py::test_counting_bad_output_lets_a_bad_prompt_take_a_single_provider_offline` shows exactly this: with counting on, a bad canary prompt opens the only provider's breaker and the *stable* prompt then gets 503.
- Cost of not counting: a provider that always garbles is still called first on every contract request, then failed over (one wasted call and its latency each time). `BAD_OUTPUT_COUNTS_TOWARD_BREAKER=true` is the opt-in for that case. The ratio window (>=5 samples, >=50% failures) means occasional bad answers would not open it either way.

## Consequences
- The gateway heals what it can check cheaply; it still cannot judge whether valid JSON is *correct*.
- Per-request validation costs a JSON parse (small, not measured here).
- `ENFORCE_CONTRACTS=false` turns enforcement off (used by the bench's "protections off" mode).
