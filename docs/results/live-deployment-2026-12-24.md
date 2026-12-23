# Live deployment verification — 2026-12-24 (IST)

## Environment

- UI: https://llm-gateway-delta-pearl.vercel.app (Vercel)
- Gateway: https://llm-gateway-rzzf.onrender.com (Render Docker, FastAPI)
- Shared state: Upstash Redis over TLS; /status reported `state_backend: redis`.
- Public demo: mock providers only, no billable real-provider calls. Free hosting plans.
- Base application: main commit `4719ba79c8f98e255183ce4ec4d2cc439a20408f`.
- Temporary diagnostic deployment: branch `diagnose-render-proxy`, commit `336505bd223c384a143581440c8ea9be7104c2d7`.

## Recorded results

These are summaries of live browser observations and the owner's terminal output. All provider faults and replies were simulated; the network, hosting, TLS and Redis connectivity checks were against the deployed system.

| Check | Observed result |
|---|---|
| Base local predeploy | 494 passed, 1 skipped; 92.96% core coverage; lint, mypy and secret scan passed |
| Live mock normal / failover / recovery | HTTP 200, two requests automatically failed over to mock-b; mock-a breaker opened and later closed on a successful probe |
| Agent task copy-1 with provider_down | Protections on: verified correct after 3 recovered steps; off: failed with HTTP 503 at step 1 |
| Prompt canary | Simulated candidate rolled back after request 50 (0/30 valid, stable 20/20) |
| Diagnostic branch predeploy | 497 passed, 1 skipped, 6 SQLite warnings; 92.98% core coverage |
| Final diagnostic branch postdeploy | 11 passed, 0 failed, 0 skipped, HTTP 429 on request 27 of the bounded burst, Retry-After 47 seconds |

The postdeploy script checked health/readiness, Redis, mock-only traffic, allowed and rejected CORS origins, seven protected endpoints returning 401/403, SSE streaming with [DONE], frontend reachability, secret-pattern scan, and a bounded 30/minute limiter test.

## Reverse proxy diagnosis

Five redacted observations were taken through a temporary admin-only diagnostic on the Render service. The three ordinary requests had a stable client fingerprint followed by two changing proxy fingerprints. Forged single-address and double-address prefixes remained in the chain. The client was third from the right in all five observations. The stable address also matched the observed CF-Connecting-IP and True-Client-IP fingerprints. No raw visitor IPs or authentication tokens are recorded here.

Hop 0 selected a forgeable first entry. Hops 1 and 2 selected variable proxy addresses. The live service was configured with TRUST_PROXY_HEADERS=true and PROXY_HOPS=3, after which the postdeploy suite passed. The restored-main forged-header verification remains pending at the time of this report. This observed topology is deployment-specific.

## Reproduce

From the repository root:

```bash
bash scripts/predeploy_check.sh
bash scripts/postdeploy_check.sh https://llm-gateway-rzzf.onrender.com https://llm-gateway-delta-pearl.vercel.app
```

The final check sends up to 31 mock chat requests and may temporarily exhaust the caller's per-minute allowance. Use --skip-burst to omit it.

## Limitations

No real model quality or performance measurements, sustained load, uptime, Redis failure recovery on this host, or cold-start distributions were established. The public demo is shared and uses free-tier resources and ephemeral local traces. The mutation score is historical, limited to three modules, and was not rerun on the deployed version. The protected diagnostic branch is temporary; the regular main application does not expose that diagnostic endpoint.
