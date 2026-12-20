# Semantic cache threshold sweep: local:all-MiniLM-L6-v2 (simulated: hand-written pairs, local machine, no real-traffic claim)

git `2552c37` · 30 paraphrase + 30 near-miss pairs (small, hand-written sample).
Paraphrase similarity range 0.82-0.99; near-miss range 0.39-0.99.

| threshold | precision | recall | wrong-hit rate |
|---|---|---|---|
| 0.5 | 53% | 100% | 90% (27/30) |
| 0.6 | 56% | 100% | 80% (24/30) |
| 0.7 | 62% | 100% | 60% (18/30) |
| 0.75 | 68% | 100% | 47% (14/30) |
| 0.8 | 71% | 100% | 40% (12/30) |
| 0.85 | 84% | 90% | 17% (5/30) |
| 0.9 | 86% | 80% | 13% (4/30) |
| 0.95 | 77% | 33% | 10% (3/30) |
