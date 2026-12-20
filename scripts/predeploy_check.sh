#!/usr/bin/env bash
# Pre-deploy checks. Static only: starts no server, sends no request, reads no .env.
#   scripts/predeploy_check.sh [--quick]     (--quick skips the test suite, ruff and mypy)
# Uses .venv if present, else python3.
set -u
cd "$(dirname "$0")/.."
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3
FAILED=0
step() { echo; echo "== $1"; shift; "$@" || { echo "FAILED: $*"; FAILED=1; }; }

step "static checks (render.yaml, vercel.json, VITE_ variables)" "$PY" scripts/predeploy_checks.py
step "secret scan" "$PY" scripts/secret_scan.py
if [ "${1:-}" != "--quick" ]; then
  step "ruff" "$PY" -m ruff check .
  step "mypy" "$PY" -m mypy core providers evals forensics agent bench main.py config.py ml
  step "tests + coverage gate" "$PY" -m pytest -q --cov --cov-fail-under=90
fi
echo
if [ "$FAILED" = 0 ]; then echo "PREDEPLOY: all checks passed"; else echo "PREDEPLOY: FAILED"; fi
exit "$FAILED"
