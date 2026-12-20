# Coverage (core/)

Command: `.venv/bin/python -m pytest -q --cov --cov-report=term`
Local machine, redis-server installed (real-Redis tests ran), 2026-12-21.
Phase 0 start: 113 tests, core/ 97%. After Phase 2: 258 tests, core/ 94% (branch coverage on).
CI gate: 90% (`--cov-fail-under=90`), i.e. measured minus a margin; CI installs redis-server so it runs the same tests.
Weakest modules: streaming.py 83%, redact.py 84%, cost.py 85%.
