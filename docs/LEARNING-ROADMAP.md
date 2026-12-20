# Learning roadmap: rebuild this without AI

Work in order. Each step has a target file, what to prove with tests, and a pointer to the concept notes (`docs/CONCEPTS.md`) and the log (`LEARN.md`). Do not read the real implementation until you have written yours and its tests; then diff.

| # | Build | Prove with tests | Read first |
|---|---|---|---|
| 1 | `core/breaker.py`: pure function over a result window and a clock | opens at the ratio, half-open probe limit, closes on success, Hypothesis: never negative counts | LEARN.md (breaker slice) |
| 2 | `core/failover.py`: ordered providers, retry with backoff, 429 cooldown, 401 stops | each error type goes down its own path | LEARN.md slices 2-3 |
| 3 | `core/headers.py`: required headers with clear 400s | missing / too long / bad run id | LEARN slice 1 |
| 4 | Sliding-window limiter as a pure function, then as a Redis Lua script with an in-memory twin | same decisions in both implementations (property test) | CONCEPTS 4 |
| 5 | Budgets with reserve/settle/release | no double-spend under concurrency | CONCEPTS 5 |
| 6 | SSE streaming with a commit point | failover before first chunk, interruption event after, cancel propagates | `docs/STREAMING.md` |
| 7 | Tracing with redaction and tenant isolation | other tenant gets 404 | CONCEPTS 1 |
| 8 | Run forensics: first observed failure vs inferred cause | `confirmed` is never true | CONCEPTS 3 |
| 9 | Eval harness: scorers, bootstrap CI, regression gate | gate fails on a worse variant, passes on identical | `docs/EVALS.md` |
| 10 | Agent loop and path-confined tools | traversal, absolute path, symlink escapes | CONCEPTS 9 |
| 11 | Bench with paired statistics | ON vs OFF per scenario | `docs/BENCH.md` |
| 12 | Exact cache, then semantic cache and its threshold sweep | namespace isolation, LRU, TTL; predict the threshold first | CONCEPTS 11 |
| 13 | Cost-aware router and cascade | tier order, failover preserved, escalation reason | CONCEPTS 12 |
| 14 | Tiny trained router (PyTorch offline, pure Python online) | parity test between the two | CONCEPTS 13 |
| 15 | Prompt canary with two-proportion rollback | equal variants never roll back; peeking experiment | CONCEPTS 14 |
| 16 | Guardrails and their evaluation | detection and false-positive table with misses listed | CONCEPTS 15 |
| 17 | Fault experiments | write the expected result before you run | `docs/EXPERIMENTS.md` |
| 18 | SLO recording rules and burn-rate alerts | derive 14.4x and 6x yourself | `docs/SLO.md` |
| 19 | Two replicas on one Redis | breaker opened on A respected by B | `docs/MULTI-REPLICA.md` |

## Habits this repo tries to teach
- Write the expected result before the experiment. Report mismatches.
- Keep what is observed apart from what is inferred.
- Label every number with how it was produced; never quote one you did not measure.
- Prefer a tiny, readable module you can rewrite from memory over a clever one.
- Test the failure path (Redis dead, provider slow, client gone), not just the happy path.

See also `docs/INTERVIEW.md` for 60-second and 3-minute explanations and 17 questions from beginner to advanced.
