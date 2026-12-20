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


def _tenant_for_key(token: str, s) -> str | None:
    for tenant, key in s.tenant_keys.items():
        if key and token and hmac.compare_digest(token, key):
            return tenant
    return None


def authenticate(headers, s) -> Principal | None:
    token = bearer(headers) or headers.get("x-admin-token", "")
    if not token:
        return None
    if s.admin_token and hmac.compare_digest(token, s.admin_token):
        return Principal("admin")
    if tenant := (_tenant_for_key(token, s) or _tenant_for_key(headers.get("x-tenant-key", ""), s)):
        return Principal("tenant", tenant)
    return None


def tenant_identity_problem(headers, s) -> tuple[int, str, str] | None:
    """TENANT_KEYS is optional. When a tenant has a key, nobody else may claim its name.

    - key presented (Bearer or x-tenant-key) for tenant A but x-tenant says B -> 403
    - x-tenant names a keyed tenant but no valid key is presented            -> 401
    - x-tenant names an unkeyed tenant (e.g. the public demo)                 -> allowed
    """
    if not s.tenant_keys:
        return None
    claimed = headers.get("x-tenant", "")
    owner = (_tenant_for_key(bearer(headers), s) or _tenant_for_key(headers.get("x-tenant-key", ""), s))
    if owner is not None and owner != claimed:
        return 403, "tenant_mismatch", f"this key belongs to tenant '{owner}', not '{claimed}'"
    if claimed in s.tenant_keys and owner is None:
        return 401, "tenant_key_required", f"tenant '{claimed}' requires its key"
    return None
