# Running more than one gateway replica

## What is shared and what is not
| state | where it lives | shared across replicas? |
|---|---|---|
| circuit breaker windows and open/half-open state | Redis (memory fallback) | yes, while Redis is up |
| chaos switch (simulated faults) | Redis | yes |
| per-IP rate limit, daily cap | Redis (atomic Lua sliding window) | yes |
| tenant budgets, idempotency keys | Redis | yes |
| response cache, coalescing, retry/hedge budgets, concurrency limiter | process memory | **no** (per replica) |
| prompt rollout statistics | process memory | **no** (each replica decides its own rollback) |
| traces (SQLite) | one file/`:memory:` per process | **no** |

## Verified with real processes
`python -m experiments.multi_replica` starts a local `redis-server` and two uvicorn processes (A and B), mock providers only, and checks (raw output in `docs/results/multi-replica.md`):
1. A chaos switch set through A is seen by B.
2. Traffic sent only to A opens the breaker for the failing provider; **B, which never called it, skips it** (`skipped_breaker_open`) on its first request.
3. The per-IP limit (10/min in this run) is enforced across both replicas: 10 accepted in total.
4. After Redis is killed both replicas report `state_backend: memory`; the breaker and the chaos switch are gone (the provider is tried again), and the rate limit becomes per replica (each replica accepted 9 more requests, so the effective limit rose from 10 to about 18-20 per minute).
It is also a test: `tests/test_multi_replica.py`.

## What changes when Redis dies (honest list)
- Requests keep succeeding; nothing else is promised (`docs/RELIABILITY-GUARANTEES.md`).
- Rate limits, daily caps and budgets multiply by the replica count.
- A breaker opened earlier is forgotten, so a failing provider is probed again by every replica.
- Idempotency keys no longer protect against a retry that lands on a different replica.
- When Redis returns, state is shared again; counters that accumulated in memory are not merged back.

## nginx and Grafana (syntax-checked only)
- `ops/nginx.conf`: least-connections upstream with passive health checks, retries on the other replica, SSE-safe (`proxy_buffering off`), overwrites `X-Forwarded-For`. Run the gateways with `TRUST_PROXY_HEADERS=true` **only** behind it.
- Compose profiles: `docker compose --profile replicas up --build` (gateway-a, gateway-b, nginx on :8080) and `--profile grafana` (Grafana with a provisioned Prometheus datasource and dashboard). **Neither was started** (Docker was not run in this build). What was checked: YAML/JSON parse, brace balance and `;` termination in nginx.conf, profiles present, memory limits present, no inline Grafana password (`tests/test_ops_configs.py`). Check for real with:
  `docker run --rm -v "$PWD/ops/nginx.conf:/etc/nginx/nginx.conf:ro" nginx:1.27-alpine nginx -t`
- Set a Grafana admin password through a Docker secret/file; do not commit one.
