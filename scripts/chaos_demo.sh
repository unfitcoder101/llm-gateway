#!/usr/bin/env bash
# Chaos demo (SIMULATED failures, MOCK providers only).
# Sends public requests (no key -> the gateway only routes to mocks), breaks mock-a,
# and prints which provider served each request. Ends with the breaker summary
# and puts mock-a back to "ok" (its breaker then needs its cooldown + one probe).
#
# Usage: scripts/chaos_demo.sh [gateway_url]      default http://localhost:8000
set -uo pipefail
U="${1:-http://localhost:8000}"
B='{"messages":[{"role":"user","content":"chaos demo"}]}'

if ! curl -sf -o /dev/null "$U/health"; then
  echo "gateway not reachable at $U" >&2; exit 1
fi

# Only ever touch providers the gateway itself labels as mock.
mocks=$(curl -s "$U/status" | python3 -c 'import json,sys; print(" ".join(p["name"] for p in json.load(sys.stdin)["providers"] if p["kind"]=="mock"))')
case " $mocks " in *" mock-a "*) ;; *) echo "mock-a is not configured as a mock provider here; aborting" >&2; exit 1;; esac

chaos() {  # chaos <mock> <mode>
  local code; code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$U/chaos/$1?mode=$2")
  [ "$code" = 200 ] || { echo "chaos $1=$2 failed (HTTP $code)" >&2; exit 1; }
}

n=0
req() {  # one public request -> one table row
  n=$((n + 1))
  local hdr out code served ms
  hdr=$(mktemp)
  out=$(curl -s -o /dev/null -D "$hdr" -w '%{http_code} %{time_total}' "$U/v1/chat/completions" \
        -H 'content-type: application/json' -H 'x-tenant: chaos-demo' -H 'x-feature: demo' \
        -H "x-request-id: demo-$n-$RANDOM" -d "$B")
  code=${out% *}
  ms=$(python3 -c "print(round(${out#* } * 1000))")
  served=$(grep -i '^x-served-by:' "$hdr" | tr -d '\r' | awk '{print $2}')
  rm -f "$hdr"
  printf '%-4s %-12s %-6s %8s   %s\n' "$n" "${served:--}" "$code" "$ms" "$1"
}

for m in $mocks; do chaos "$m" ok; done
printf '%-4s %-12s %-6s %8s   %s\n' "#" "x-served-by" "status" "ms" "phase"
printf -- '---- ------------ ------ --------   -----\n'
for _ in 1 2 3; do req "healthy"; done
chaos mock-a fail
for _ in 1 2 3 4 5 6; do req "mock-a=fail (simulated)"; done

echo
echo "breaker summary (from /status):"
curl -s "$U/status" | python3 -c "$(cat <<'PY'
import json, sys
for p in json.load(sys.stdin)["providers"]:
    left = "  half-open in %.0fs" % p["cooldown_left_s"] if p["breaker"] == "open" else ""
    print("  %-8s %-5s breaker=%-9s chaos=%s%s" % (p["name"], p["kind"], p["breaker"], p["chaos"], left))
PY
)"

chaos mock-a ok
echo
echo "mock-a set back to ok. Latency above is measured by curl (simulated, mock providers)."
