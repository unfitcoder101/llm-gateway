#!/usr/bin/env bash
# Post-deploy check of a RUNNING gateway. Prints a PASS/FAIL table, exits 1 if anything FAILED.
#
#   scripts/postdeploy_check.sh <gateway-url> <frontend-url> [--skip-burst]
#
# What it sends: only public, token-less requests (it never sends a provider key, the gateway key,
# the chaos token or an admin token, and it never reads them from your environment).
#
# HEADS UP, the rate-limit check sends up to (limit + 1) chat requests in a row, where `limit` is
# rate_limit_per_min read from /status (30 by default on Render). Those use some of the public
# daily cap, and for one minute afterwards YOUR IP gets 429 on the chat endpoint. It runs LAST.
# Skip it with --skip-burst. It is also skipped if limit + 1 is more than BURST_MAX (default 60).
set -u

GW="${1:-}"; UI="${2:-}"; SKIP_BURST=0
[ "${3:-}" = "--skip-burst" ] && SKIP_BURST=1
BURST_MAX="${BURST_MAX:-60}"
if [ -z "$GW" ] || [ -z "$UI" ]; then
  echo "usage: $0 <gateway-url> <frontend-url> [--skip-burst]" >&2; exit 2
fi
GW="${GW%/}"; UI="${UI%/}"
EVIL="https://evil.example"

T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
N=0; PASSES=0; FAILS=0; SKIPS=0
ROWS=""
row() {  # row <PASS|FAIL|SKIP> <name> <detail>
  case "$1" in PASS) PASSES=$((PASSES+1));; FAIL) FAILS=$((FAILS+1));; SKIP) SKIPS=$((SKIPS+1));; esac
  ROWS="$ROWS$(printf '%-5s | %-44s | %s' "$1" "$2" "$3")"$'\n'
}
# req <curl args...>  -> sets CODE, HDR (file), BODY (file). Never sends credentials.
req() {
  N=$((N+1)); HDR="$T/h$N"; BODY="$T/b$N"
  CODE=$(curl -s -m 60 -o "$BODY" -D "$HDR" -w '%{http_code}' "$@" 2>/dev/null) || CODE=000
}
hdr() { grep -i "^$1:" "$HDR" | head -1 | cut -d: -f2- | tr -d '\r' | sed 's/^ *//'; }
chat() {  # chat <extra curl args...>
  req -X POST "$GW/v1/chat/completions" -H 'content-type: application/json' \
      -H 'x-tenant: postdeploy' -H 'x-feature: check' -H "x-request-id: pd-$N-$RANDOM" \
      -d '{"messages":[{"role":"user","content":"hi"}]}' "$@"
}

echo "Checking gateway $GW with frontend origin $UI"
if [ "$SKIP_BURST" = 0 ]; then
  echo "NOTE: the last check sends up to (rate_limit_per_min + 1) chat requests to test the per-IP limit;"
  echo "      your IP will get 429 on chat for about a minute afterwards. Use --skip-burst to avoid it."
fi
echo "(the first request can take a minute if the Render free instance is asleep)"
echo

# ---- 1. health and ready (with patience for a cold start)
req --retry 4 --retry-delay 10 --retry-connrefused -m 90 "$GW/health"
if [ "$CODE" = 200 ] && grep -q '"ok"' "$BODY"; then row PASS "/health" "200"; else row FAIL "/health" "HTTP $CODE (is the URL right? is the service live?)"; fi
req "$GW/ready"
if [ "$CODE" = 200 ]; then row PASS "/ready" "200"; else row FAIL "/ready" "HTTP $CODE (no providers configured?)"; fi

# ---- 2. state backend
req "$GW/status"
STATUS_CODE="$CODE"; cp "$BODY" "$T/status.json"
BACKEND=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('state_backend','?'))" "$T/status.json" 2>/dev/null || echo "?")
if [ "$STATUS_CODE" = 200 ] && [ "$BACKEND" = redis ]; then
  row PASS "/status state_backend is redis" "redis"
else
  row FAIL "/status state_backend is redis" "HTTP $STATUS_CODE, state_backend=$BACKEND (memory = cannot reach Redis: see docs/DEPLOY.md troubleshooting)"
fi
LIMIT=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['config']['rate_limit_per_min'])" "$T/status.json" 2>/dev/null || echo "")

# ---- 3. a public chat request is served by a mock
chat
SERVED=$(hdr x-served-by)
case "$SERVED" in
  mock*) [ "$CODE" = 200 ] && row PASS "public chat served by a mock" "x-served-by: $SERVED" || row FAIL "public chat served by a mock" "HTTP $CODE" ;;
  *)     row FAIL "public chat served by a mock" "HTTP $CODE, x-served-by='$SERVED'" ;;
esac
cp "$HDR" "$T/leak-chat.h"; cp "$BODY" "$T/leak-chat.b"

# ---- 4. CORS: browser can read x-served-by from the frontend origin
req -X OPTIONS "$GW/v1/chat/completions" -H "Origin: $UI" -H 'Access-Control-Request-Method: POST' \
    -H 'Access-Control-Request-Headers: content-type,x-tenant,x-feature,x-request-id'
PRE_ORIGIN=$(hdr access-control-allow-origin); PRE_CODE="$CODE"
chat -H "Origin: $UI"
POST_ORIGIN=$(hdr access-control-allow-origin); EXPOSE=$(hdr access-control-expose-headers)
if [ "$PRE_ORIGIN" = "$UI" ] && [ "$POST_ORIGIN" = "$UI" ] && echo "$EXPOSE" | grep -qi 'x-served-by'; then
  row PASS "CORS: frontend origin allowed, x-served-by exposed" "preflight $PRE_CODE, allow-origin=$POST_ORIGIN"
else
  row FAIL "CORS: frontend origin allowed, x-served-by exposed" "preflight allow-origin='$PRE_ORIGIN', response allow-origin='$POST_ORIGIN', expose has x-served-by: $(echo "$EXPOSE" | grep -qi x-served-by && echo yes || echo no). Fix ALLOWED_ORIGINS (exact scheme+host, no trailing slash)"
fi
cp "$HDR" "$T/leak-cors.h"; cp "$BODY" "$T/leak-cors.b"

# ---- 5. a wrong origin is refused
req -X OPTIONS "$GW/v1/chat/completions" -H "Origin: $EVIL" -H 'Access-Control-Request-Method: POST'
BAD_PRE=$(hdr access-control-allow-origin)
chat -H "Origin: $EVIL"
BAD_POST=$(hdr access-control-allow-origin)
if [ -z "$BAD_PRE" ] && [ -z "$BAD_POST" ]; then
  row PASS "wrong origin is refused" "no allow-origin header for $EVIL"
else
  row FAIL "wrong origin is refused" "allow-origin preflight='$BAD_PRE' response='$BAD_POST' (ALLOWED_ORIGINS must not contain * or $EVIL)"
fi

# ---- 6. admin, trace, run and rollout endpoints refuse without a token
BAD=""
for spec in "GET /runs" "GET /rollouts" "GET /trace/pd-none" "GET /runs/x" "GET /runs/x/diagnosis" "POST /runs/x/events" "POST /rollouts/demo-json"; do
  m=${spec%% *}; p=${spec#* }
  req -X "$m" "$GW$p" -H 'content-type: application/json' -d '{}'
  case "$CODE" in 401|403) ;; *) BAD="$BAD $m $p->$CODE" ;; esac
done
if [ -z "$BAD" ]; then row PASS "admin/trace/run/rollout refuse without token" "7 endpoints all 401/403"; else row FAIL "admin/trace/run/rollout refuse without token" "not refused:$BAD"; fi

# ---- 7. streaming works on a mock
req -N -X POST "$GW/v1/chat/completions" -H 'content-type: application/json' \
    -H 'x-tenant: postdeploy' -H 'x-feature: stream' -H "x-request-id: pd-stream-$RANDOM" \
    -d '{"stream":true,"messages":[{"role":"user","content":"hi"}]}'
SSE_SERVED=$(hdr x-served-by); CT=$(hdr content-type)
if [ "$CODE" = 200 ] && echo "$CT" | grep -qi 'text/event-stream' && grep -q '^data: ' "$BODY" && grep -q '\[DONE\]' "$BODY" && case "$SSE_SERVED" in mock*) true;; *) false;; esac; then
  row PASS "streaming works on a mock" "SSE chunks + [DONE], served by $SSE_SERVED"
else
  row FAIL "streaming works on a mock" "HTTP $CODE, content-type='$CT', served-by='$SSE_SERVED', [DONE] seen: $(grep -q '\[DONE\]' "$BODY" && echo yes || echo no)"
fi
cp "$HDR" "$T/leak-sse.h"; cp "$BODY" "$T/leak-sse.b"

# ---- 8. frontend reachable (extra)
req "$UI/"
if [ "$CODE" = 200 ]; then row PASS "frontend URL answers" "200"; else row FAIL "frontend URL answers" "HTTP $CODE"; fi

# ---- 9. no secret-looking string in any response seen so far (headers + bodies)
cp "$T/status.json" "$T/leak-status.b"
req "$GW/metrics"; cp "$BODY" "$T/leak-metrics.b"; cp "$HDR" "$T/leak-metrics.h"
PATTERN='gsk_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{30,}|rediss?://[^ "<>]*:[^ "<>@]+@|-----BEGIN [A-Z ]*PRIVATE KEY|[Bb]earer [A-Za-z0-9._~+/=-]{20,}|upstash\.io'
LEAK=$(cat "$T"/leak-* 2>/dev/null | grep -Eo "$PATTERN" | head -3 | cut -c1-12 | tr '\n' ' ')
if [ -z "$LEAK" ]; then row PASS "no secret-looking string in responses" "checked chat, CORS, SSE, /status, /metrics headers+bodies"; else row FAIL "no secret-looking string in responses" "pattern hit (first chars only): $LEAK"; fi

# ---- 10. per-IP rate limit (LAST: it uses up this IP's chat budget for a minute)
if [ "$SKIP_BURST" = 1 ]; then
  row SKIP "per-IP rate limit returns 429" "--skip-burst"
elif ! [[ "$LIMIT" =~ ^[0-9]+$ ]]; then
  row FAIL "per-IP rate limit returns 429" "could not read rate_limit_per_min from /status"
elif [ $((LIMIT + 1)) -gt "$BURST_MAX" ]; then
  row SKIP "per-IP rate limit returns 429" "limit $LIMIT + 1 requests > BURST_MAX=$BURST_MAX (raise BURST_MAX to run it)"
else
  FIRST429=0; OKS=0; RA=""
  for i in $(seq $((LIMIT + 1))); do
    chat
    if [ "$CODE" = 429 ]; then FIRST429=$i; RA=$(hdr retry-after); break; elif [ "$CODE" = 200 ]; then OKS=$((OKS+1)); fi
  done
  if [ "$FIRST429" -gt 0 ] && [ -n "$RA" ]; then
    row PASS "per-IP rate limit returns 429" "limit $LIMIT/min: 429 on request $FIRST429 of this burst, retry-after ${RA}s (earlier checks already used a few)"
  elif [ "$FIRST429" -gt 0 ]; then
    row FAIL "per-IP rate limit returns 429" "429 on request $FIRST429 but no retry-after header"
  else
    row FAIL "per-IP rate limit returns 429" "no 429 in $((LIMIT + 1)) requests (limit $LIMIT): per-IP limit not working, or every request seems to come from a different IP (check PROXY_HOPS / TRUST_PROXY_HEADERS)"
  fi
fi

echo "RESULT | CHECK                                        | DETAIL"
echo "-------+----------------------------------------------+--------------------------------------------"
printf '%s' "$ROWS"
echo
echo "$PASSES passed, $FAILS failed, $SKIPS skipped"
[ "$FAILS" = 0 ]
