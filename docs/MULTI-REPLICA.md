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

## nginx and Grafana (run in Docker, Phase 9)
- `ops/nginx.conf`: least-connections upstream with passive health checks, retries on the other replica, SSE-safe (`proxy_buffering off`), overwrites `X-Forwarded-For`. Run the gateways with `TRUST_PROXY_HEADERS=true` **only** behind it. `nginx -t` passes (`docs/results/docker/config-checks.txt`).
- Compose profiles: `NGINX_PORT=8081 GRAFANA_ADMIN_PASSWORD=<yours> docker compose -f docker-compose.yml -f ops/compose.mocks-only.yml --profile replicas --profile grafana up --build` (gateway-a, gateway-b, nginx on `$NGINX_PORT` (default 8080), Grafana on localhost:3000). The override file keeps `.env` out of the containers (mock providers only). Every container has a memory cap; measured use is in `docs/results/docker/memory-usage-replicas.txt`.
- Measured (simulated, mock providers, local machine; raw: `docs/results/docker/multi-replica-compose.txt`): breaker opened on replica A by traffic sent only to A was already `open` on B, and B then skipped mock-a (`skipped_breaker_open` +6, no new mock-a calls) without ever having seen it fail.
- Grafana 11.2.0 (`docs/results/docker/grafana.txt`): datasource health OK, folder "Gateway" and dashboard "LLM gateway" provisioned, all 6 panel queries run through Grafana's own query API with no errors. The cache panel is empty unless the cache is enabled. Not done here: Grafana was queried through its API, not looked at in a browser.
- A bug found this way: the SLO ratio rules were empty when there were no 5xx series (fixed with `or vector(0)`, regression test in `tests/test_ops_configs.py`).
- Set a Grafana admin password yourself (`GRAFANA_ADMIN_PASSWORD`); do not commit one. Port 8080 may be taken on your machine (it was here): use `NGINX_PORT`.
