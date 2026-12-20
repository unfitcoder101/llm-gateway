# Exercise 4: the failover loop

`route(providers, body, gate=None, retries=1, backoff_base_s=0.2, sleep=asyncio.sleep)` is an async function in
`my_failover.py`. (The real gateway version also has hedging, budgets and a concurrency limiter; this exercise is
the core loop only.)

A provider has `.name` and `async chat(body)` which returns a dict or raises `ProviderError` (from
`core.errors`; its `.kind` is one of `timeout`, `server_error`, `rate_limited`, `auth`, `bad_request`, and it has
`.status` and `.retry_after`). The optional `gate` has `async skip_reason(name)` (a short reason string, or `None`
meaning "go ahead") and `async record(name, outcome, retry_after)`.

Return an object with:
- `.provider`: name of the provider that answered, or `None`
- `.response`: its reply, or `None`
- `.attempts`: a list of objects with `.provider` and `.outcome`, in the order things happened
- `.stopped`: the attempt that stopped routing (auth / bad_request), else `None`
You define the classes (a dataclass `Attempt(provider, outcome, status=None)` and a `RouteResult` are enough).

## The loop, per provider, in the given order
1. Ask the gate (if there is one). If it gives a reason, add an attempt with outcome `"skipped_" + reason`
   and move to the next provider WITHOUT calling it.
2. Call it. Outcomes: `"ok"` or the error kind (`"timeout"`, `"server_error"`, ...). A call that raises
   something that is not a `ProviderError` counts as `"server_error"` (a buggy provider must not crash the gateway).
3. Report EVERY outcome (including "ok") to the gate with `record(name, outcome, retry_after)`.
4. What next:
   - ok: return it.
   - `timeout` or `server_error`: retry the SAME provider, at most `retries` extra times, awaiting
     `sleep(delay)` before each retry with `delay = backoff_base_s * 2**retry_number + random jitter in
     [0, backoff_base_s)` where `retry_number` is 0 for the first retry. After the last retry, move on.
   - `rate_limited` (429): no retry; move to the next provider.
   - `auth` or `bad_request`: STOP everything: set `.stopped` to that attempt and return (no more providers).
     Failing over would hide a wrong key, or repeat a bad request on every provider.
5. If every provider failed or was skipped, return with `.provider = None`.

Each retry is its own entry in `.attempts`.

Why: this is the heart of the gateway; the order of these rules is the whole design.
