"""Error kinds a provider call can end in.

Providers raise ProviderError(kind=...). The failover loop only looks at
`kind` to decide what to do next, so adding a new provider never changes
the routing rules.
"""
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

TIMEOUT = "timeout"            # connect or read timeout
SERVER_ERROR = "server_error"  # 5xx or connection error
RATE_LIMITED = "rate_limited"  # 429
AUTH = "auth"                  # 401 / 403 -> our key is wrong; never retry
BAD_REQUEST = "bad_request"    # other 4xx -> the request itself is bad
BAD_OUTPUT = "bad_output"      # HTTP 200 but the reply broke the caller's output contract (core/contract.py)


class ProviderError(Exception):
    def __init__(self, provider: str, kind: str, status: int | None = None,
                 retry_after: float | None = None, detail: str = ""):
        super().__init__(f"{provider}: {kind} ({status}) {detail}".strip())
        self.provider = provider
        self.kind = kind
        self.status = status
        self.retry_after = retry_after
        self.detail = detail


MAX_RETRY_AFTER_S = 300  # never trust a header to park a provider for longer


def classify_status(status: int) -> str:
    """Map an HTTP status from a provider to an error kind."""
    if status == 429:
        return RATE_LIMITED
    if status in (401, 403):
        return AUTH
    if status >= 500:
        return SERVER_ERROR
    return BAD_REQUEST


def parse_retry_after(value: str | None) -> float | None:
    """Retry-After is either seconds ("7") or an HTTP date. Returns seconds or None."""
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        seconds = max(0.0, (when - datetime.now(UTC)).total_seconds())
    if seconds < 0:
        return None
    return min(seconds, MAX_RETRY_AFTER_S)
