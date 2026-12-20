# Exercise 2: sliding-window limiter (a pure function)

Rule: at most `limit` accepted events in ANY span of `window_s` seconds (not "per calendar minute": a fixed
window lets 30 requests through at 00:59 and 30 more at 01:00).

Write `window_decide(log, limit, window_s, now)` in `my_limiter.py`.
`log` is the list of timestamps of events accepted so far (oldest first). Return a tuple
`(allowed, new_log, retry_after_s)`:

- First drop every timestamp that fell out of the window. An event at time `t` is still inside while
  `t > now - window_s` (an event exactly `window_s` old is already out).
- If fewer than `limit` remain: allowed. `new_log` = the remaining timestamps plus `now`; `retry_after_s` = 0.0.
- Otherwise: refused. `new_log` = the remaining timestamps (do NOT add `now`: a refused event does not count);
  `retry_after_s` = how long until the OLDEST remaining event leaves the window, i.e. `oldest + window_s - now`.
- Edge case: if nothing is left in the window but `limit` is 0, refuse with `retry_after_s = window_s`.
- Do not modify the list you were given.

Why: the same decision runs in memory and, as a Lua script, in Redis, so every gateway replica agrees.
