"""Error kinds a provider call can end in.

Providers raise ProviderError(kind=...). The failover loop only looks at
`kind` to decide what to do next, so adding a new provider never changes
the routing rules.
"""

TIMEOUT = "timeout"            # connect or read timeout
SERVER_ERROR = "server_error"  # 5xx or connection error
RATE_LIMITED = "rate_limited"  # 429
AUTH = "auth"                  # 401 / 403 -> our key is wrong; never retry
BAD_REQUEST = "bad_request"    # other 4xx -> the request itself is bad


class ProviderError(Exception):
    def __init__(self, provider: str, kind: str, status: int | None = None,
                 retry_after: float | None = None, detail: str = ""):
        super().__init__(f"{provider}: {kind} ({status}) {detail}".strip())
        self.provider = provider
        self.kind = kind
        self.status = status
        self.retry_after = retry_after
        self.detail = detail
