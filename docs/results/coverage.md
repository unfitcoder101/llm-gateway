# Coverage (core/)

Command: `.venv/bin/python -m pytest -q --cov --cov-report=term`
Local machine, redis-server installed (real-Redis tests ran). Re-measured at the end of Phase 8 (git: see STATE.md): 446 passed, 1 skipped; TOTAL below is the whole measured source set at the time (`[tool.coverage.run]` in pyproject.toml), branch coverage on.
History: Phase 0 start 113 tests / 97%; after Phase 2 258 tests / 94%; end of Phase 7 359 tests / 93.8%; end of Phase 8 446 tests / 94%.
CI gate: 90% (`--cov-fail-under=90`), i.e. measured minus a margin; CI installs redis-server so it runs the same tests (the gate itself has never been run on GitHub: nothing was pushed).
Weakest modules now: embed.py 72% (ApiEmbedder is never run: it needs a real key), streaming.py 83%, redact.py 84%.

```
Name                  Stmts   Miss Branch BrPart  Cover   Missing
-----------------------------------------------------------------
core/__init__.py          0      0      0      0   100%
core/atomic.py            3      0      0      0   100%
core/auth.py             32      0     16      0   100%
core/breaker.py          50      0     18      0   100%
core/budget.py           60      3     16      2    93%   92, 101, 104
core/cache.py            75      1     22      2    97%   93->90, 104
core/catalog.py          14      2      4      0    89%   39-40
core/chaos.py            56      5     20      4    88%   36, 68, 70, 72-73
core/coalesce.py         34      0      4      0   100%
core/contract.py         69      5     38      3    91%   40-41, 56, 58->63, 72-73
core/cost.py             12      1      2      1    86%   26
core/demo.py             34      0      6      0   100%
core/embed.py            44     13      2      0    72%   58-62, 65-68, 75-77, 80-81
core/errors.py           39      0     10      0   100%
core/failover.py        164      1     68      3    98%   126, 187->186, 209->201
core/guardrails.py       50      0     14      0   100%
core/headers.py          29      1     16      1    96%   27
core/health.py           97      2     22      1    97%   29-30
core/idempotency.py      42      3     12      1    89%   50-52
core/limiter.py           7      0      4      0   100%
core/metrics.py          48      0     10      0   100%
core/ml_router.py        17      0      0      0   100%
core/pipeline.py        372     26    136     13    92%   97-98, 115, 129-130, 163, 177-180, 240-242, 246, 250->252, 253, 295, 349, 377-378, 387->389, 390, 415->417, 423, 466, 483-484, 490-491
core/prompts.py          76      2     24      0    98%   51-52
core/protect.py          31      0      4      0   100%
core/redact.py           24      3      8      2    84%   31-32, 35
core/router.py           69      3     22      1    96%   67, 111-112
core/safety.py           63      5     28      3    91%   69, 85, 88, 95-96
core/sanitize.py         11      0      8      0   100%
core/state.py           125      4     20      2    96%   145->149, 151->exit, 158-159, 180-181
core/streaming.py       135     19     32      8    83%   37, 48, 52->46, 54-56, 69-77, 79->81, 83->85, 90, 97-98, 147-148, 176->exit, 178->exit
core/trace.py            81      4     12      0    96%   47-52
-----------------------------------------------------------------
TOTAL                  1963    103    598     47    94%
```
