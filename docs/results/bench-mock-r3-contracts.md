# Benchmark: bench-mock-r3-contracts

- label: **simulated, mock providers, local machine**
- command: `python -m bench.run --repeats 3 --out docs/results/bench-mock-r3-contracts`
- date: 2026-12-21 01:56:00  git: 930a845  repeats: 3  tasks: 24  mock mistake rate: 0.12

| scenario | protections | runs | pass rate | 95% CI | mean steps | p95 latency ms | est. tokens | est. cost USD |
|---|---|---|---|---|---|---|---|---|
| none | off | 72 | 98.6% | 95.8%-100.0% | 3.22 | 21.0 | 50123 | 0 |
| none | on | 72 | 87.5% | 79.2%-94.4% | 3.06 | 18.3 | 43342 | 0 |
| provider_down | off | 72 | 0.0% | 0.0%-0.0% | 2.0 | 11.2 | 0 | 0 |
| provider_down | on | 72 | 87.5% | 79.2%-94.4% | 3.06 | 36.3 | 43342 | 0 |
| flaky_provider | off | 72 | 75.0% | 65.3%-84.7% | 3.97 | 27.6 | 40350 | 0 |
| flaky_provider | on | 72 | 87.5% | 79.2%-94.4% | 3.06 | 43.0 | 43342 | 0 |
| provider_slow | off | 72 | 0.0% | 0.0%-0.0% | 2.0 | 451.3 | 0 | 0 |
| provider_slow | on | 72 | 87.5% | 79.2%-94.4% | 3.06 | 533.7 | 43342 | 0 |
| bad_json | off | 72 | 0.0% | 0.0%-0.0% | 14.0 | 122.7 | 430680 | 0 |
| bad_json | on | 72 | 87.5% | 79.2%-94.4% | 3.06 | 19.6 | 43342 | 0 |
| mid_stream_break | off | 72 | 0.0% | 0.0%-0.0% | 2.0 | 13.9 | 0 | 0 |
| mid_stream_break | on | 72 | 98.6% | 95.8%-100.0% | 3.56 | 25.5 | 50123 | 0 |

## Paired comparison (same task and repeat, ON minus OFF)

| scenario | pairs | pass-rate diff | 95% CI | McNemar p |
|---|---|---|---|---|
| none | 72 | -0.111 | -0.181 to -0.042 | 0.00781 |
| provider_down | 72 | +0.875 | +0.792 to +0.944 | 0.0 |
| flaky_provider | 72 | +0.125 | +0.014 to +0.250 | 0.06357 |
| provider_slow | 72 | +0.875 | +0.792 to +0.944 | 0.0 |
| bad_json | 72 | +0.875 | +0.792 to +0.944 | 0.0 |
| mid_stream_break | 72 | +0.986 | +0.958 to +1.000 | 0.0 |

## Forensics on failed runs (first OBSERVED failure group; counts)

- 160 x `http_error:all_providers_down:mock-agent-a`
- 73 x `bad_output:bad_output:-`
- 72 x `agent_error:agent_error:-`
- 40 x `http_error:bad_output:mock-agent-a,mock-agent-b`
- 7 x `verifier_fail:verifier_fail:-`
- 1 x `tool_error:tool_error:-`

Costs are 0 because the providers are mocks; token counts are estimates (~4 chars/token).
Mock policy mistakes are scripted and seeded: this does not measure real model quality.
