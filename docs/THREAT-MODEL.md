# Threat model

Scope: the gateway (FastAPI), its state (Redis, SQLite), the public demo and the control-room UI.
This is a learning/portfolio project; "known gaps" are listed honestly.

## Assets
| Asset | Why it matters |
|---|---|
| Provider API keys (Groq, Gemini) | Cost and abuse; live only in server env vars |
| `GATEWAY_API_KEY`, `CHAOS_TOKEN`, admin token | Unlock real providers, chaos and trace data |
| Trace / run data | May contain prompts; tenant-private |
| Provider quota and money | Public traffic must not burn it |
| Availability of the demo | Breaker/chaos state must not be sabotaged by visitors |

## Attackers
1. Anonymous internet visitor (scripts, floods, prompt abuse).
2. A tenant trying to read another tenant's traces.
3. A malicious prompt/tool output trying to inject instructions into the demo agent.
4. An operator mistake (committing `.env`, leaving chaos on).

## Mitigations (implemented)
| Threat | Mitigation | Where |
|---|---|---|
| Public use of paid providers | Mock-only unless Bearer `GATEWAY_API_KEY` and `DEMO_USE_REAL_PROVIDERS` | `core/safety.py` |
| Flooding | Per-IP limit, global daily cap, input/output clamps, header length limits | `core/safety.py` |
| Public chaos on real providers | `x-chaos-token` required, not allowed by CORS | `main.py` |
| Key theft via frontend | Keys server-side only; secret scan in CI; `.env` untracked | CI, `.gitignore` |
| Vulnerable dependencies | `pip-audit` in CI | `.github/workflows/ci.yml` |
| Spoofed X-Forwarded-For | Trusted only with `TRUST_PROXY_HEADERS` | `core/safety.py` |
| Cross-tenant trace reads | Admin token and tenant filter (Phase 1) | `core/trace.py` |
| Prompt leakage into logs | Redaction by default (hash + snippet) | `core/trace.py` |
| Demo-agent filesystem escape | Resolved-path check, symlink refusal (Phase 3), NOT a production sandbox | `agent/tools.py` |

## Known gaps
- Rate limits trust the socket IP; behind NAT many users share one limit, and IPv6 users can rotate addresses.
- Per-IP limits are local to a replica while Redis is down.
- `x-tenant` is self-declared unless `TENANT_KEYS` is configured.
- Guardrails (Phase 5) are pattern based: they miss novel injections and can block benign text.
- No TLS termination or WAF in this repo; assume a platform proxy provides TLS.
- The demo agent's tool sandbox is a path check, not a container or seccomp jail.
- LLM-judge scoring can be gamed and has bias; see `docs/EVALS.md`.
