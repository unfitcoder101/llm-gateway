# Eval report: evals-replay-baseline

- label: **simulated, mock providers, local machine (synthetic replay cassette: checks the harness, not model quality)**
- command: `python -m evals.run --url http://localhost:8101 --variant baseline --label simulated, mock providers, local machine (synthetic replay cassette: checks the harness, not model quality) --out docs/results/evals-replay-baseline --concurrency 8`
- date: 2026-12-21 00:46:03  git: b15a62e  variant: baseline
- **unreviewed (draft) labels: 161 of 161**

| category | n | pass rate | 95% CI |
|---|---|---|---|
| OVERALL | 161 | 88.8% | 83.9% to 93.2% |
| classification | 40 | 92.5% | 82.5% to 100.0% |
| extraction | 40 | 90.0% | 80.0% to 97.5% |
| factual_qa | 41 | 78.0% | 65.8% to 90.2% |
| instruction_following | 40 | 95.0% | 87.5% to 100.0% |

latency p50/p95 ms: 6.3 / 10.7
estimated cost USD (config prices, verify before quoting): 0.0
cache hit rate: 0.0%   served_by: {'mock-replay': 161}   non-200: 0

CI runs use a synthetic replay cassette: this checks the harness, not model quality.
