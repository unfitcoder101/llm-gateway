"""Required request headers.

Every chat request must say WHO is calling (x-tenant), WHAT feature it is for
(x-feature) and carry an id we can trace in logs (x-request-id).
If one is missing or blank we reject with 400 and name the header.
"""
import re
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


RUN_ID_OK = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")


def run_headers(headers: Mapping[str, str]) -> tuple[str | None, int | None, str | None]:
    """Optional x-run-id / x-step. Returns (run_id, step, bad_header_name)."""
    run_id = headers.get("x-run-id")
    step_raw = headers.get("x-step")
    if run_id is not None and not RUN_ID_OK.match(run_id):
        return None, None, "x-run-id"
    step = None
    if step_raw is not None:
        if not step_raw.isdigit() or len(step_raw) > 6:
            return None, None, "x-step"
        step = int(step_raw)
    if step is not None and run_id is None:
        return None, None, "x-run-id"  # a step without a run makes no sense
    return run_id, step, None
