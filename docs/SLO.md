# Service level objective and burn-rate alerts

**SLI** (what we measure): the share of `/v1/chat/completions` responses that are not 5xx (`gateway_requests_total{status}`).
**SLO** (the target): 99.5% over 30 days. This is an *example target*, a policy choice for the demo, not a measurement of anything.
**Error budget:** 0.5% of requests may fail in 30 days. **Burn rate:** observed error ratio divided by 0.005. A burn rate of 1 uses exactly the budget over 30 days.

## Why two windows per alert
A single "error rate > X" alert is either too slow (long window) or too noisy and slow to reset (short window). The multi-window, multi-burn-rate pattern (Google SRE Workbook) fixes both:

| alert | burn rate | long window | short window | `for` | meaning |
|---|---|---|---|---|---|
| `GatewayErrorBudgetFastBurn` (page) | 14.4x | 1h | 5m | 2m | 2% of the monthly budget gone in an hour |
| `GatewayErrorBudgetSlowBurn` (ticket) | 6x | 6h | 30m | 15m | 5% of the budget gone in six hours |

The long window proves the burn is sustained; the short window makes the alert stop soon after the problem is fixed.

## Files
`ops/slo-rules.yml` (recording rules and alerts, mounted by `docker-compose.yml`), referenced from `ops/prometheus.yml`. Existing basic rules stay in `ops/prometheus-rules.yml`.

## What is verified and what is not
- Verified: YAML parses, both rule files are loaded and mounted, every series an alert uses is recorded, each alert has two windows (`tests/test_ops_configs.py`).
- Verified in Docker (Phase 9): `promtool check rules` succeeds (7 + 5 rules) and a running Prometheus 3.5.0 loaded all three rule groups healthy (`docs/results/docker/`). Command: `docker run --rm -v "$PWD/ops:/ops:ro" --entrypoint promtool prom/prometheus:v3.5.0 check rules /ops/slo-rules.yml`
- Not simulated: no outage was replayed through Prometheus, so alert timing is the textbook behaviour of the pattern, not something measured on this stack.

## Honest caveats
- Mock traffic and 5xx caused by deliberately injected chaos count as errors, so the SLI is only meaningful with real traffic.
- A request answered by a backup provider counts as a success, which is the point of failover. `gateway_failovers_total` shows how hard the backup worked.
- Traffic-poor services make ratio-based alerts jumpy; at very low request rates add a minimum-rate condition.
