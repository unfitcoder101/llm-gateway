# ADR 0004: Public chaos only affects mock providers

Status: accepted (`main.py` chaos route, `core/safety.py`)

## Context
The demo is more convincing if visitors can break a provider and watch failover. But a public
button that can disable a paid provider is a denial-of-service switch.

## Options
1. No public chaos. Safe, but a boring demo.
2. Public chaos on everything. Anyone can take the real path down.
3. **Public chaos on mocks only; real providers need `x-chaos-token` (chosen).**

## Decision
`POST /chaos/{provider}` for a real provider needs `CHAOS_TOKEN`. `x-chaos-token` is not in the CORS
allowed headers, so a browser page can never send it. Public chat traffic only reaches mocks.
Chaos results are always labelled "simulated"; the mock is always labelled "mock".

## Tradeoffs
Visitors never see a real model fail over; the demo proves the mechanism, not real-provider behaviour.
