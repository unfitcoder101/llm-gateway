# Running against real providers (explicit opt-in only)

The owner ran a bounded local Groq pilot on 2026-12-24. See [the evidence and limits](results/groq-pilot-2026-12-24/README.md). Tests, CI, mock benchmarks, and the public deployment do not make real-provider calls.

## Safe Groq-only pilot

Keep provider keys in your local `.env` or environment. Never paste keys into chat, commit them, or print them. Confirm the key belongs to a Free Plan project with sufficient remaining quota; paid use requires a separate explicit spending decision. Model availability and limits change. The old default model IDs and illustrative catalog prices may no longer reflect active offerings.

```bash
# Plan: no network calls, balanced five-item prefix per category
.venv/bin/python -m evals.groq_baseline
# Opt in only when you have confirmed the budget; enter the requested count
.venv/bin/python -m evals.groq_baseline --run
```

This runner uses a local in-process ASGI gateway, no listening public server, one Groq model (`openai/gpt-oss-20b`), memory state, one concurrent request, 5 RPM, 20 maximum provider attempts, zero retries, no fallback or cache, no streaming. Reduce the pilot with `--per-category 1` (four requests); reduce RPM with `--rpm 2`. Results are recorded in `evals/out/groq-*/` including a dataset snapshot, JSON report, markdown report and local traces DB. Review before sharing. Never upload a trace database, keys, or private prompts.

## Review and reproduce without spending quota

Use `python -m evals.review --status` and `python -m evals.review --reviewer "Your Name" --category classification` (repeat for other categories). A draft score is not an independent human-validated quality claim. Never enter a choice letter after selecting edit: the next prompt expects the corrected answer. Review a varied/held-out sample before interpreting accuracy. Re-score saved responses with `evals.scorers.score` rather than calling a provider again when only labels/scorers change.

## Optional advanced runs (not done in this pilot)

The older `scripts/run_real_baseline.sh` can use multiple providers and retries; its planner uses placeholder prices and is not a hard bound on attempts. Do not run it as-is for a free-quota single-provider test. Review current model IDs, provider permissions, prices, retries, fallback, output/token limits, and the budget first. Real routing, cascade, multi-provider comparisons, SSE TTFT and API embeddings remain unverified. `ApiEmbedder` is in `core/embed.py`; see `docs/EVALS.md` for evaluation details. Real cassette recording is not implemented; carefully review any saved replies for sensitive content before replay use.

## Before quoting any number

Report the run date and git SHA (including dirty status), exact model ID, dataset snapshot and label-review fraction, request count, settings, provider-token usage, latency measurement location and method, and whether charging was verified. Prices are not a receipt. Do not extrapolate a small non-random prefix or mock fault experiment to production quality or uptime. Keep the public demo mock-only.
