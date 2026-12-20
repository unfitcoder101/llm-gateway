# Cache and routing: what was measured (all simulated)

Every number below is in `docs/results/` with command, git SHA and label. None comes from a real model.

## Semantic cache sweep (`python -m evals.semantic_eval --embedder trigram|local`)
60 hand-written pairs: 30 paraphrases (reuse is right), 30 near-misses (reuse is a wrong hit).
- **trigram-hash** (no model): paraphrase similarity 0.13-0.81, near-miss up to 0.98. At 0.8 it reuses 17% of paraphrases and still 40% of near-misses. **No threshold separates the classes.** It is a spelling matcher.
- **local all-MiniLM-L6-v2**: paraphrases 0.82-0.99. At 0.85: precision 84%, recall 90%, wrong-hit rate 17%. At 0.90: 86% / 80% / 13%. At 0.95: 77% / 33% / 10%. Even a real embedder reuses some near-misses (small negation/number/entity changes) at every threshold we swept.
- Conclusion kept in config: semantic cache is OFF by default; exact cache is the safe default when enabled. Treat 0.95 as a placeholder until measured on your traffic. 60 pairs is a small sample.

## Routing comparison (`python -m evals.route_eval`, synthetic tiers)
Held-out 42 items. The "cheap" and "strong" tiers are replay cassettes with *assumed* accuracies (see the header of `evals/route_eval.py`).
- always-cheap 69.0% pass, lowest cost; always-strong 100% (an artefact of 95% assumed accuracy on a 42-item sample) at ~11.5x the cost.
- The heuristic (complexity) and the learned router (ml, trained on the train split) trace a cost/pass-rate curve between them; the thresholds are swept and all shown, not tuned on the test split. In this run the learned router at 0.9 reached 92.9% at 0.00083 USD tier-equivalent vs 100% at 0.00112 for always-strong.
- **Cascade escalated zero times here**: the cheap tier's wrong answers in this run were fluent (valid JSON with a wrong value), which `validate_reply` cannot see. That is the documented limitation, shown as measured.
- Intervals are wide (42 items). Differences between neighbouring rows are not significant.
