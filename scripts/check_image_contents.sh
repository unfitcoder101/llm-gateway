#!/usr/bin/env bash
# Check the Docker image's CONTENTS without Docker: copy only what the Dockerfile COPYs, build a fresh
# venv from requirements.txt (Python 3.13, like the image), start uvicorn from the read-only copy and
# run scripts/smoke.sh against it. Usage: scripts/check_image_contents.sh [port]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; PORT="${1:-8131}"
T="$(mktemp -d)"; PID=""
cleanup() { [ -n "$PID" ] && kill "$PID" 2>/dev/null || true; chmod -R u+w "$T" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
mkdir -p "$T/app" "$T/data"; cd "$ROOT"
cp requirements.txt "$T/app/"
grep -E '^COPY ' Dockerfile | grep -v requirements.txt | while read -r _ rest; do
  dest="${rest##* }"; srcs="${rest% *}"; mkdir -p "$T/app/$dest"
  for s in $srcs; do if [ -d "$s" ]; then cp -R "$s/." "$T/app/$dest/"; else cp "$s" "$T/app/$dest/"; fi; done
done
find "$T/app" -name __pycache__ -prune -exec rm -rf {} +
uv venv -q "$T/venv" -p 3.13
uv pip install -q --python "$T/venv/bin/python" -r "$T/app/requirements.txt"
chmod -R a-w "$T/app"                      # /app is not writable for the non-root user
cd "$T/app"
PROVIDER_ORDER=mock-a,mock-b REDIS_URL="" TRACE_DB="$T/data/traces.db" \
  "$T/venv/bin/uvicorn" main:create_app --factory --port "$PORT" --log-level warning &
PID=$!
for _ in $(seq 40); do curl -sf "localhost:$PORT/health" >/dev/null 2>&1 && break; sleep 0.25; done
"$ROOT/scripts/smoke.sh" "http://localhost:$PORT"
echo "image contents OK"
