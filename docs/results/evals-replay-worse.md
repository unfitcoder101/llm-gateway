# Eval report: evals-replay-worse

- label: **simulated, mock providers, local machine (synthetic replay cassette: checks the harness, not model quality)**
- command: `python -m evals.run --url http://localhost:8101 --variant worse --label simulated, mock providers, local machine (synthetic replay cassette: checks the harness, not model quality) --out docs/results/evals-replay-worse --concurrency 8`
- date: 2026-12-21 00:46:03  git: b15a62e  variant: worse
- **unreviewed (draft) labels: 161 of 161**

| category | n | pass rate | 95% CI |
|---|---|---|---|
| OVERALL | 161 | 58.4% | 50.9% to 65.8% |
| classification | 40 | 47.5% | 32.5% to 62.5% |
| extraction | 40 | 65.0% | 50.0% to 80.0% |
| factual_qa | 41 | 68.3% | 53.7% to 82.9% |
| instruction_following | 40 | 52.5% | 37.5% to 67.5% |

latency p50/p95 ms: 6.2 / 10.7
estimated cost USD (config prices, verify before quoting): 0.0
cache hit rate: 0.0%   served_by: {'mock-replay': 161}   non-200: 0

CI runs use a synthetic replay cassette: this checks the harness, not model quality.
