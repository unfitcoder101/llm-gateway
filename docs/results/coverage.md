# Coverage (core/)

Command: `.venv/bin/python -m pytest -q --cov --cov-report=term`
Run on a local machine with redis-server installed (real-Redis tests ran).
Measured at start of Phase 0: 113 tests, core/ 97% (branch coverage on).
CI has no redis-server, so CI measures slightly lower; the CI gate is 90%, a margin below the measurement.
