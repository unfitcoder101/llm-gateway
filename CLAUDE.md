# Rules for this repo                                          
- Never commit .env or any secret. Read keys only from environment variables.
- The mock provider must always be labelled "mock" in code, UI and docs.
- Never invent numbers (latency, uptime, failover time). Only report measured values,
  and call chaos results "simulated".        
- Keep core logic in small, readable, commented modules:
  core/headers.py, core/failover.py, core/breaker.py
  (the owner must be able to explain and rewrite them from memory).        
- Keep Docker services small (Mac with limited resources).
- After every slice: run tests, commit, and append to LEARN.md.
- Disk is tight (about 7 GB free at the start): keep Docker images small (slim/alpine),
  no heavy downloads without asking, and leave Grafana until the slice 8 stop.
- System Python is 3.14 and Node is 25 (very new). If a dependency fails to build,
  say so and propose Python 3.12 or 3.13 (for example via uv) instead of workarounds.
- Never read, print or log the contents of .env. Load it only through code (python-dotenv).
