# Benchmark: bench-mock-r3

- label: **simulated, mock providers, local machine**
- command: `python -m bench.run --repeats 3 --out docs/results/bench-mock-r3 --export-candidates evals/candidates.jsonl`
- date: 2026-12-21 01:14:46  git: fb39dfc+dirty  repeats: 3  tasks: 24  mock mistake rate: 0.12

| scenario | protections | runs | pass rate | 95% CI | mean steps | p95 latency ms | est. tokens | est. cost USD |
|---|---|---|---|---|---|---|---|---|
| none | off | 72 | 98.6% | 95.8%-100.0% | 3.22 | 18.2 | 50123 | 0 |
| none | on | 72 | 98.6% | 95.8%-100.0% | 3.22 | 17.0 | 50123 | 0 |
| provider_down | off | 72 | 0.0% | 0.0%-0.0% | 2.0 | 9.8 | 0 | 0 |
| provider_down | on | 72 | 98.6% | 95.8%-100.0% | 3.22 | 31.7 | 50123 | 0 |
| flaky_provider | off | 72 | 76.4% | 66.7%-86.1% | 4.07 | 22.0 | 41241 | 0 |
| flaky_provider | on | 72 | 98.6% | 95.8%-100.0% | 3.22 | 46.2 | 50123 | 0 |
| provider_slow | off | 72 | 0.0% | 0.0%-0.0% | 2.0 | 411.7 | 0 | 0 |
| provider_slow | on | 72 | 98.6% | 95.8%-100.0% | 3.22 | 523.4 | 50123 | 0 |
| bad_json | off | 72 | 0.0% | 0.0%-0.0% | 14.0 | 99.0 | 430680 | 0 |
| bad_json | on | 72 | 0.0% | 0.0%-0.0% | 14.0 | 85.2 | 430680 | 0 |
| mid_stream_break | off | 72 | 0.0% | 0.0%-0.0% | 2.0 | 12.3 | 0 | 0 |
| mid_stream_break | on | 72 | 98.6% | 95.8%-100.0% | 3.56 | 23.0 | 50123 | 0 |

## Paired comparison (same task and repeat, ON minus OFF)

| scenario | pairs | pass-rate diff | 95% CI | McNemar p |
|---|---|---|---|---|
| none | 72 | +0.000 | +0.000 to +0.000 | 1.0 |
| provider_down | 72 | +0.986 | +0.958 to +1.000 | 0.0 |
| flaky_provider | 72 | +0.222 | +0.125 to +0.319 | 3e-05 |
| provider_slow | 72 | +0.986 | +0.958 to +1.000 | 0.0 |
| bad_json | 72 | +0.000 | +0.000 to +0.000 | 1.0 |
| mid_stream_break | 72 | +0.986 | +0.958 to +1.000 | 0.0 |

## Forensics on failed runs (first OBSERVED failure group; counts)

- 160 x `http_error:all_providers_down:mock-agent-a`
- 145 x `bad_output:bad_output:-`
- 72 x `agent_error:agent_error:-`
- 6 x `verifier_fail:verifier_fail:-`

Costs are 0 because the providers are mocks; token counts are estimates (~4 chars/token).
Mock policy mistakes are scripted and seeded: this does not measure real model quality.
