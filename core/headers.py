"""Required request headers.

Every chat request must say WHO is calling (x-tenant), WHAT feature it is for
(x-feature) and carry an id we can trace in logs (x-request-id).
If one is missing or blank we reject with 400 and name the header.
"""
from collections.abc import Mapping

REQUIRED_HEADERS = ("x-tenant", "x-feature", "x-request-id")
MAX_HEADER_LEN = 128  # keeps logs and metric labels sane


def missing_header(headers: Mapping[str, str]) -> str | None:
    """Return the name of the first missing/blank required header, or None."""
    for name in REQUIRED_HEADERS:
        value = headers.get(name)
        if value is None or not value.strip():
            return name
    return None


def too_long_header(headers: Mapping[str, str]) -> str | None:
    """Return the name of the first required header that is too long, or None."""
    for name in REQUIRED_HEADERS:
        if len(headers.get(name, "")) > MAX_HEADER_LEN:
            return name
    return None
