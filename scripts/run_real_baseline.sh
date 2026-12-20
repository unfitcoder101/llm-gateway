#!/usr/bin/env bash
# REAL-provider eval baseline. YOU run this, later, on purpose. The assistant never did.
#
#   LIMIT=20 RPM=10 scripts/run_real_baseline.sh
#
# What it does: prints the planned request count and a cost ESTIMATE, asks you to type the request count to
# confirm, starts a local gateway (real providers enabled, throttled), runs the golden evals through it, and
# saves the raw output under docs/results/real/<timestamp>/. It never reads .env itself: the gateway process loads
# provider keys through the app's own settings loader (python-dotenv), and a fresh random gateway key is generated
# for this run only. Nothing is printed that could contain a key. Nothing is committed or pushed.
set -euo pipefail
cd "$(dirname "$0")/.."
# Use the project venv if there is one (local), else whatever python3 is on PATH (CI).
if [ -z "${PY:-}" ]; then if [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY="$(command -v python3)"; fi; fi
LIMIT="${LIMIT:-20}"          # items to run (0 = all 161)
RPM="${RPM:-10}"              # client-side throttle; keep at or below your slowest provider's free-tier limit
PORT="${PORT:-8199}"
STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="docs/results/real/$STAMP"

echo "=== REAL provider baseline: plan ==="
"$PY" -m evals.real_plan --limit "$LIMIT" --rpm "$RPM" --check-keys
N=$("$PY" -c "from evals.real_plan import plan; print(plan($LIMIT, $RPM)['requests'])")
echo
echo "This will send $N REAL requests to your Groq/Gemini accounts (git: $(git rev-parse --short HEAD), $(date -u +%FT%TZ))."
echo "Review labels first (python -m evals.review --status): scores against draft labels are not a quality claim."
read -r -p "Type the number $N to confirm, anything else aborts: " ANSWER
[ "$ANSWER" = "$N" ] || { echo "aborted, nothing sent."; exit 1; }

mkdir -p "$OUT"
export GATEWAY_API_KEY="$("$PY" -c 'import secrets; print(secrets.token_urlsafe(32))')"   # this run only
PID=""
cleanup() { [ -n "$PID" ] && kill "$PID" 2>/dev/null || true; }
trap cleanup EXIT

PROVIDER_ORDER="groq,gemini" DEMO_USE_REAL_PROVIDERS=true RATE_LIMIT_PER_MIN=100000 DAILY_CAP=100000 \
MAX_INPUT_CHARS=10000 REDIS_URL="" TRACE_DB="$OUT/traces.db" TRACE_STORE_FULL_PROMPTS=false \
  "$PY" -m uvicorn main:create_app --factory --port "$PORT" --log-level warning > "$OUT/gateway.log" 2>&1 &
PID=$!
for _ in $(seq 60); do curl -sf "localhost:$PORT/ready" >/dev/null 2>&1 && break; sleep 0.5; done
curl -sf "localhost:$PORT/ready" >/dev/null || { echo "gateway did not become ready; see $OUT/gateway.log"; exit 1; }

echo "=== running (throttled to $RPM/min, one request at a time) ==="
"$PY" -m evals.run --url "http://localhost:$PORT" --api-key-env GATEWAY_API_KEY \
  --label "real providers, local machine" --concurrency 1 --max-rpm "$RPM" --limit "$LIMIT" \
  --out "$OUT/baseline" | tee "$OUT/run.log"

cat > "$OUT/README.md" <<NOTE
Real-provider baseline, $STAMP, git $(git rev-parse --short HEAD), LIMIT=$LIMIT RPM=$RPM.
Label: real providers, local machine. Raw model replies are in baseline.json. Labels were NOT all human-reviewed
(see the report header). Review the files before committing; nothing here was committed for you.
NOTE
echo "saved: $OUT/ (baseline.json, baseline.md, traces.db, gateway.log)"
