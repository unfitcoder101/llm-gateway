#!/usr/bin/env bash
# Smoke test: health, ready, one public chat request, one metrics scrape.
# Exits non-zero on the first failure. Usage: scripts/smoke.sh [gateway_url]
set -euo pipefail
U="${1:-http://localhost:8000}"
fail() { echo "FAIL: $*" >&2; exit 1; }
pass() { echo "ok   $*"; }

curl -sf "$U/health" | grep -q '"ok"' || fail "/health"
pass "/health"

curl -sf "$U/ready" >/dev/null || fail "/ready (no providers configured?)"
pass "/ready"

hdr=$(mktemp); trap 'rm -f "$hdr"' EXIT
code=$(curl -s -o /dev/null -D "$hdr" -w '%{http_code}' "$U/v1/chat/completions" \
  -H 'content-type: application/json' -H 'x-tenant: smoke' -H 'x-feature: smoke' \
  -H "x-request-id: smoke-$(date +%s)" -d '{"messages":[{"role":"user","content":"ping"}]}')
[ "$code" = 200 ] || fail "chat returned HTTP $code"
served=$(grep -i '^x-served-by:' "$hdr" | tr -d '\r' | awk '{print $2}')
[ -n "$served" ] || fail "chat response has no x-served-by header"
pass "chat (public) served by $served"

curl -sf "$U/metrics" | grep -q '^gateway_requests_total' || fail "/metrics has no gateway_requests_total"
pass "/metrics"
echo "smoke test passed"
