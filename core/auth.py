"""Who is calling a protected endpoint?

Three kinds of caller:
  admin   - Bearer ADMIN_TOKEN. May read everything.
  tenant  - Bearer <key from TENANT_KEYS>. May read only that tenant's data.
  nobody  - anything else. Always refused.
Both comparisons are constant-time. If ADMIN_TOKEN and TENANT_KEYS are unset,
every protected endpoint refuses everyone (closed by default).
"""
import hmac
from dataclasses import dataclass


@dataclass(frozen=True)
class Principal:
    kind: str                 # "admin" | "tenant"
    tenant: str | None = None  # set for kind == "tenant"


def bearer(headers) -> str:
    scheme, _, token = (headers.get("authorization") or "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def authenticate(headers, s) -> Principal | None:
    token = bearer(headers) or headers.get("x-admin-token", "")
    if not token:
        return None
    if s.admin_token and hmac.compare_digest(token, s.admin_token):
        return Principal("admin")
    for tenant, key in s.tenant_keys.items():
        if key and hmac.compare_digest(token, key):
            return Principal("tenant", tenant)
    return None
