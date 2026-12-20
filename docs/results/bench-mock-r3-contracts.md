# Benchmark: bench-mock-r3-contracts

- label: **simulated, mock providers, local machine**
- command: `python -m bench.run --repeats 3 --out docs/results/bench-mock-r3-contracts`
- date: 2026-12-21 01:57:23  git: aa61664  repeats: 3  tasks: 24  mock mistake rate: 0.12

| scenario | protections | runs | pass rate | 95% CI | mean steps | p95 latency ms | est. tokens | est. cost USD |
|---|---|---|---|---|---|---|---|---|
| none | off | 72 | 98.6% | 95.8%-100.0% | 3.22 | 21.0 | 50123 | 0 |
| none | on | 72 | 98.6% | 95.8%-100.0% | 3.22 | 22.0 | 49911 | 0 |
| provider_down | off | 72 | 0.0% | 0.0%-0.0% | 2.0 | 11.2 | 0 | 0 |
| provider_down | on | 72 | 98.6% | 95.8%-100.0% | 3.22 | 34.2 | 49911 | 0 |
| flaky_provider | off | 72 | 69.4% | 58.3%-79.2% | 4.11 | 26.7 | 41099 | 0 |
| flaky_provider | on | 72 | 98.6% | 95.8%-100.0% | 3.22 | 43.9 | 49911 | 0 |
| provider_slow | off | 72 | 0.0% | 0.0%-0.0% | 2.0 | 447.9 | 0 | 0 |
| provider_slow | on | 72 | 98.6% | 95.8%-100.0% | 3.22 | 534.5 | 49911 | 0 |
| bad_json | off | 72 | 0.0% | 0.0%-0.0% | 14.0 | 121.8 | 430680 | 0 |
| bad_json | on | 72 | 98.6% | 95.8%-100.0% | 3.22 | 21.2 | 49911 | 0 |
| mid_stream_break | off | 72 | 0.0% | 0.0%-0.0% | 2.0 | 13.4 | 0 | 0 |
| mid_stream_break | on | 72 | 98.6% | 95.8%-100.0% | 3.56 | 25.4 | 50123 | 0 |

## Paired comparison (same task and repeat, ON minus OFF)

| scenario | pairs | pass-rate diff | 95% CI | McNemar p |
|---|---|---|---|---|
| none | 72 | +0.000 | +0.000 to +0.000 | 1.0 |
| provider_down | 72 | +0.986 | +0.958 to +1.000 | 0.0 |
| flaky_provider | 72 | +0.292 | +0.194 to +0.403 | 0.0 |
| provider_slow | 72 | +0.986 | +0.958 to +1.000 | 0.0 |
| bad_json | 72 | +0.986 | +0.958 to +1.000 | 0.0 |
| mid_stream_break | 72 | +0.986 | +0.958 to +1.000 | 0.0 |

## Forensics on failed runs (first OBSERVED failure group; counts)

- 164 x `http_error:all_providers_down:mock-agent-a`
- 74 x `bad_output:bad_output:-`
- 72 x `agent_error:agent_error:-`
- 7 x `verifier_fail:verifier_fail:-`

Costs are 0 because the providers are mocks; token counts are estimates (~4 chars/token).
Mock policy mistakes are scripted and seeded: this does not measure real model quality.
