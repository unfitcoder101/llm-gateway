# Streaming (SSE): behaviour and deviations

Request: `POST /v1/chat/completions` with `"stream": true`. Response: `text/event-stream`.
Public callers may stream, but only from **mock** providers (they never reach real ones anyway).
Trusted callers (Bearer `GATEWAY_API_KEY` + `DEMO_USE_REAL_PROVIDERS`) may stream real providers.

## The commit rule (the important part)
```
client ──request──> gateway ──open stream──> provider A
                       │  wait for FIRST chunk (STREAM_TTFT_TIMEOUT_S)
        BEFORE commit  │  A errors / stalls / is empty -> retry or fail over to B. Client sees nothing.
        ───────────────┼──────────────────────────── first content chunk sent = COMMIT
        AFTER commit   │  A breaks or stalls (STREAM_IDLE_TIMEOUT_S) -> NO failover, NO restart.
                       │  Send an error event, then [DONE]. Count it as a failure for A's breaker.
```
Why: after the client has seen "The capital of Fr", starting provider B would produce a second,
different answer. Either you glue them together (wrong text) or restart (duplicate text). We refuse both.
Tests: `tests/test_streaming.py::test_mid_stream_break_never_fails_over_and_never_duplicates`.

## Client cancellation
When the client disconnects, the SSE generator is cancelled/closed. `finally` closes the provider
stream (for real providers that closes the HTTP response, which tells the upstream to stop), frees the
provider's concurrency slot, and records the stream as `cancelled` (NOT counted against the provider).
Tests: `test_client_leaving_closes_the_provider_stream_and_frees_the_slot`,
`test_real_socket_disconnect_cancels_the_upstream_stream` (a real TCP socket and real uvicorn).

## Stalls
- no first chunk within `STREAM_TTFT_TIMEOUT_S` (default 10 s) -> pre-commit: fail over
- no chunk for `STREAM_IDLE_TIMEOUT_S` (default 15 s) after commit -> interrupt (error event)

## Wire format
Chunks are `chat.completion.chunk` objects: first `delta: {"role":"assistant","content":""}`, then
`delta: {"content": "..."}` pieces, then `delta: {}` with `finish_reason: "stop"`, then `data: [DONE]`.

## Documented deviations from OpenAI-compatible behaviour
1. **Interrupted stream**: we send `data: {"error": {"type": "stream_interrupted", ...}}` followed by
   `data: [DONE]` and **no `finish_reason` chunk**. OpenAI does not define this; clients should treat a
   stream without a `finish_reason` as truncated. (HTTP status is already 200 by then.)
2. No `usage` chunk (`stream_options.include_usage` is ignored); token counts in traces are estimates.
3. `n`, `logprobs`, `model`, `stream_options` are not forwarded; `model` in chunks is the provider's
   model name or `"mock"`.
4. `Idempotency-Key` with `stream: true` is rejected with 400 (a half-delivered stream cannot be replayed).
5. No hedging, coalescing or caching for streams.
6. Role chunk is emitted at commit time, i.e. only after the first provider chunk exists. A provider
   that is down never produces a role-only chunk.
7. Real-provider streaming relies on the provider's own `data:` SSE lines; non-content events are skipped.
   Real streaming was NOT exercised against a real provider (see `docs/RUN-REAL.md`).

## Metrics
`gateway_stream_ttft_seconds`, `gateway_stream_chunk_gap_seconds`, `gateway_streams_total{outcome}`,
`gateway_stream_interrupted_total`. Traces store `ttft_ms` and `error_type=stream_interrupted`.
