# Exercises: rewrite the core from memory

Five small pieces of the gateway, each with a plain-English spec (`SPEC.md`), an empty stub for YOU to fill in
(`my_*.py`) and a test file. The reference solution stays in `core/` / `forensics/`; do not open it until you are stuck.

| # | Exercise | Your file | Reference (peek last) |
|---|---|---|---|
| 1 | Header validation | `headers/my_headers.py` | `core/headers.py` |
| 2 | Sliding-window limiter | `limiter/my_limiter.py` | `core/limiter.py` |
| 3 | Circuit breaker | `breaker/my_breaker.py` | `core/breaker.py` |
| 4 | Failover loop | `failover/my_failover.py` | `core/failover.py` (the real one has extra features; the spec covers a subset) |
| 5 | First-failure finder | `first_failure/my_first_failure.py` | `forensics/analyze.py` (the spec covers a subset) |

Run one exercise (from the repo root):

```bash
.venv/bin/pytest exercises/headers -q          # starts red: your stub raises NotImplementedError
EXERCISES_USE_REFERENCE=1 .venv/bin/pytest exercises/headers -q   # green: the tests agree with the real code
```

Suggested order is the table order (easiest first). Rules of the game: write it from the spec, no copy-paste;
run the tests; when green, close the file and rewrite it a week later without looking.
`tests/test_exercises.py` checks that every exercise passes against the reference and fails against the untouched
stub, so a green run against YOUR code means something. (If you fill in a stub, that check will notice: it restores
nothing for you, so work on a copy of the repo or `git stash` before running the full suite.)
