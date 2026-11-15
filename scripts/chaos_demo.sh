#!/usr/bin/env bash
# Demo: break mock-a with the chaos switch and watch x-served-by move to mock-b.
# Leaves both mocks in "fail" at the end; reset with: curl -X POST "$U/chaos/mock-a?mode=ok"
U=${1:-http://localhost:8000}
TMP=$(mktemp)
B='{"messages":[{"role":"user","content":"hello"}]}'
req() { curl -s -D - -o "$TMP" "$U/v1/chat/completions" -H x-tenant:demo -H x-feature:smoke -H "x-request-id:$1" -H content-type:application/json -d "$B" | grep -iE "^HTTP|x-served-by" | tr -d '\r' | tr '\n' ' '; echo; }
req 1; head -c 150 "$TMP"; echo
curl -s -X POST "$U/chaos/mock-a?mode=fail"; echo
for i in 2 3 4 5; do req $i; done
curl -s $U/status | python3 -c "import json,sys;d=json.load(sys.stdin);print([(p['name'],p['kind'],p['breaker'],p['cooldown_left_s'],p['chaos']) for p in d['providers']]);print(d['requests'][0]['attempts'])"
curl -s -X POST "$U/chaos/mock-b?mode=fail" >/dev/null; req 6; head -c 300 "$TMP"; echo
