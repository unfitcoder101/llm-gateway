# Semantic cache threshold sweep: trigram-hash (simulated: hand-written pairs, local machine, no real-traffic claim)

git `2552c37` · 30 paraphrase + 30 near-miss pairs (small, hand-written sample).
Paraphrase similarity range 0.13-0.81; near-miss range 0.29-0.98.

| threshold | precision | recall | wrong-hit rate |
|---|---|---|---|
| 0.5 | 46% | 73% | 87% (26/30) |
| 0.6 | 38% | 50% | 83% (25/30) |
| 0.7 | 31% | 33% | 73% (22/30) |
| 0.75 | 32% | 30% | 63% (19/30) |
| 0.8 | 29% | 17% | 40% (12/30) |
| 0.85 | 0% | 0% | 27% (8/30) |
| 0.9 | 0% | 0% | 10% (3/30) |
| 0.95 | 0% | 0% | 3% (1/30) |
