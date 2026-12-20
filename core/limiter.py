"""Sliding-window limiter decision (pure function).

Rule: at most `limit` events in ANY span of `window_s` seconds. We keep the timestamps of the
accepted events (the "log"), drop the ones that fell out of the window, and accept the new event
only if there is room. The Redis Lua script in core/atomic.py does exactly the same on a sorted set.
"""


def window_decide(log: list[float], limit: int, window_s: float,
                  now: float) -> tuple[bool, list[float], float]:
    """Returns (allowed, new_log, retry_after_s). retry_after_s is 0 when allowed."""
    live = [t for t in log if t > now - window_s]      # strictly inside the window
    if len(live) < limit:
        return True, [*live, now], 0.0
    if not live:                                       # limit 0: nothing will ever free a slot
        return False, live, window_s
    return False, live, live[0] + window_s - now       # the oldest event frees the next slot
