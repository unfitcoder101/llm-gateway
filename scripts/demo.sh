#!/usr/bin/env bash
# Narrated demo: an agent run fails, the gateway recovers the same run, then we read the trace, get a diagnosis
# and export the failure to a regression dataset. Everything is SIMULATED: mock providers, in-process, local.
# No network, no Docker, no .env, no API keys. Writes only to a temp dir that is deleted at the end.
#
#   scripts/demo.sh            # paced for a screen recording (DEMO_PAUSE seconds between acts, default 3)
#   scripts/demo.sh --fast     # no pauses (used by tests)
set -euo pipefail
cd "$(dirname "$0")/.."
# Use the project venv if there is one (local), else whatever python3 is on PATH (CI).
if [ -z "${PY:-}" ]; then if [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY="$(command -v python3)"; fi; fi
PAUSE="${DEMO_PAUSE:-3}"
[ "${1:-}" = "--fast" ] && PAUSE=0
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
DB="$WORK/traces.db"

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
note() { printf '   %s\n' "$*"; }
beat() { [ "$PAUSE" = 0 ] || sleep "$PAUSE"; }
# Show the command with the temp dir written as $WORK, so screenshots do not expose local paths.
run()  { local shown="$*"; shown="${shown//$PY/python}"; printf '\n$ %s\n' "${shown//$WORK/\$WORK}"; "$@" 2>&1 | sed "s#$WORK#\$WORK#g"; }

say "SIMULATED DEMO: mock providers, local machine, nothing real is called"
note "Task: a small agent must copy a file using tools, via the gateway."
note "Fault: the first provider (mock-agent-a, a MOCK) is made to fail, on purpose."
beat

say "Act 1: protections OFF. One provider, no retries, no failover."
run "$PY" -m scripts.demo_run off "$DB" 2>&1 | grep -E "^RESULT|^chaos|^\\$" || true
note "The agent could not do its job: every call returned HTTP 503."
beat

say "Act 2: protections ON. Same task, same fault. The gateway fails over to the second mock."
run "$PY" -m scripts.demo_run on "$DB" 2>&1 | grep -E "^RESULT|^chaos|^\\$" || true
beat

say "Act 3: the trace timeline of both runs (read from the trace database)"
run "$PY" -m scripts.demo_run timeline "$DB" demo-off
run "$PY" -m scripts.demo_run timeline "$DB" demo-on
note "In the second run each step shows mock-agent-a failing (retried once), then mock-agent-b answering."
beat

say "Act 4: diagnosis of the failed run: first OBSERVED failure vs INFERRED cause"
run "$PY" -m forensics find --db "$DB" --run demo-off
note "The observed failure is a fact from the trace. The cause is only inferred and says so (never 'confirmed')."
beat

say "Act 5: group failures, then export the failure as a regression-dataset candidate"
run "$PY" -m forensics group --db "$DB"
run "$PY" -m forensics export --db "$DB" --out "$WORK/candidates.jsonl"
note "The exported item has status needs_human_label and no expected answer: a person must label it"
note "(python -m evals.review) before it can become a real test. This demo wrote it to a temp dir and will delete it."
"$PY" - "$WORK/candidates.jsonl" <<'PYEOF'
import json, sys
c = json.loads(open(sys.argv[1]).readline())
print(json.dumps({k: c[k] for k in ("id", "status", "source_run", "step", "failure_group", "expected")}, indent=1))
PYEOF
beat

say "Done. Every failure above was injected on purpose into mock providers. These are simulated results."
