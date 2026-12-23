# Real Groq pilot — 2026-12-24 (IST)

**Scope:** actual local ASGI gateway requests to Groq, not the public Render service, not mock traffic and not a multi-provider comparison. The repository owner ran the evaluation locally with their free-plan key and explicitly confirmed 20 calls. No additional inference was requested while verifying these artifacts.

## Reproduction

- Run ID: `groq-20261223-213312-226950` (UTC start stamp; report generated 2026-12-24 03:07:01 local time).
- Code: [33ac07e](https://github.com/unfitcoder101/llm-gateway/commit/33ac07ec23f226efb1bea3c2185b2f960ea42e44), reported as `33ac07e+dirty` because local tracked changes existed. The selected dataset snapshot is saved alongside the report rather than claiming a clean checkout.
- Model requested and returned: `openai/gpt-oss-20b` on all 20 successful requests. Gateway configuration: one real provider, memory state, disabled caching and routing, no retries or hedges, concurrency 1, 5 requests/minute, output cap 256, non-streaming.
- Plan only: `python -m evals.groq_baseline`. Run only after checking model availability, free quota and explicitly confirming: `python -m evals.groq_baseline --run`. No API keys, raw traces database, account details or payment information belong in the repository.

## Results

| Category | Requests | Deterministic scorer passes |
|---|---:|---:|
| Classification | 5 | 5 |
| Extraction | 5 | 5 |
| Factual QA | 5 | 5 |
| Instruction following | 5 | 5 |
| **Total** | **20** | **20** |

| Metric | Observed |
|---|---:|
| HTTP 200 from Groq | 20/20 |
| Non-200 responses | 0 |
| Local end-to-end p50/p95 latency (ms) | 476.4 / 864.7 |
| Provider-reported input tokens | 2,074 |
| Provider-reported completion tokens | 1,485 |
| Total tokens | 3,559 |
| Cache hits | 0 |
| Finish reason `stop` | 20/20 |
| Paid-rate reference estimate | $0.00088718 |
| Human-reviewed labels / reviewed-only passes | 1/20 (1/1 passed) |

The estimate uses the published paid rates recorded in the runner ($0.17/M input and $0.36/M completion tokens), checked 2026-12-24 at https://console.groq.com/docs/models. Actual billed spend was not measured or verified from an invoice. Token usage includes any reasoning tokens reported in the completion count. The owner showed a Free Plan account; the estimate is not a charge. TTFT was not measured. The latency includes local ASGI gateway, network and provider time; it is not Render latency. The repository percentile estimator uses index floor(q*n), capped at n-1; at n=20 its p95 is the maximum observed sample.

## Offline verification and evidence

- [Original evaluator report](baseline.json): SHA-256 `610ede01d979f25d12e98e7447e38b35edf7b6f153697a5d5ad00bee05ebc5f2`.
- Original operator-supplied dataset snapshot SHA-256 `187a946c8d81b6e4324a06238115a5b3906bbff3081a3dae683d6ad0fab429db`, matching the report. [Public snapshot](items-public.json) SHA-256 `a042f6fca6e595368aafdfdd1ce54156e5096ffe0280b6b6b798b9e9b676b301`: only reviewer identity was withheld. Labels, prompts, expected answers and scorer specifications are unchanged. The public checksum intentionally differs from the original.
- Re-ran the repository's `evals.scorers.score` offline for every paired item and saved response, reproducing all 20 passed flags, scores and details. Verified IDs, label status, model IDs, HTTP statuses, usage, cost arithmetic and percentile method against the supplied artifacts. No independent provider-side log/receipt was inspected.
- [GitHub CI run 51442747000](https://github.com/unfitcoder101/llm-gateway/actions/runs/51442747000) succeeded for the evaluator commit. CI does not execute real calls.

## Limits and what comes next

This is an exploratory, deterministic five-item prefix per category, not a random sample. All five sentiment examples are positive; all five instruction-following examples check lowercase only. Factual scorers use substring matching (e.g. `au`), and 19 labels were still drafts. A bootstrap interval of 100–100% in the original all-success sample is a degeneracy of resampling those observed outcomes, not evidence of perfect general accuracy. Do not extrapolate quality, reliability, costs or uptime to production traffic, other models, harder datasets, or real failover. A better follow-up would use independently reviewed balanced labels, varied instruction constraints, negative/neutral examples, random or held-out selection, and an explicitly approved request budget. Existing routing, failover and canary benchmark results remain simulated. The public demonstration remains mock-only.
