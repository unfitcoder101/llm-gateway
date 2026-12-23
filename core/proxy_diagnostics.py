"""Admin-only, redacted diagnostics for a deployment's forwarding chain."""

import hashlib
import hmac
import ipaddress
import secrets

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core.auth import authenticate
from core.safety import client_ip

router = APIRouter()
_SALT = secrets.token_bytes(32)
_TEST_IPS = {"192.0.2.11": "test-a", "198.51.100.22": "test-b"}


def fingerprint(value: str | None) -> str | None:
    """Process-local pseudonym; never return a raw visitor or proxy address."""
    if not value:
        return None
    try:
        address = str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return "invalid-ip"
    if address in _TEST_IPS:
        return _TEST_IPS[address]
    return hmac.new(_SALT, address.encode(), hashlib.sha256).hexdigest()[:16]


@router.get("/admin/proxy-diagnostics", include_in_schema=False)
async def proxy_diagnostics(request: Request):
    s = request.app.state.settings
    who = authenticate(request.headers, s)
    no_cache = {"Cache-Control": "no-store"}
    if who is None or who.kind != "admin":
        return JSONResponse({"error": "admin token required"}, status_code=401, headers=no_cache)
    return JSONResponse({
        "proxy_hops": s.proxy_hops,
        "trust_proxy_headers": s.trust_proxy_headers,
        "forwarded_for": [
            [fingerprint(part) for part in value.split(",")[:16]]
            for value in request.headers.getlist("x-forwarded-for")[:8]
        ],
        "cf_connecting_ip": fingerprint(request.headers.get("cf-connecting-ip")),
        "true_client_ip": fingerprint(request.headers.get("true-client-ip")),
        "x_real_ip": fingerprint(request.headers.get("x-real-ip")),
        "peer": fingerprint(request.client.host if request.client else None),
        "selected": fingerprint(client_ip(request, s.trust_proxy_headers, s.proxy_hops)),
    }, headers=no_cache)
