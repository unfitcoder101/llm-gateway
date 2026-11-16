"""Public-demo safety: who may use real providers, rate limits, and request clamps.

Rules (defaults in config.py are settings, not measurements):
  - Real providers (Groq/Gemini) only when DEMO_USE_REAL_PROVIDERS=true AND the
    caller sends `Authorization: Bearer <GATEWAY_API_KEY>`. Everyone else: mock only.
  - Per-IP limit: N requests per clock minute (fixed window, counter in the store).
  - Global daily cap: N requests per UTC day across all callers.
  - Input clamp: total message text <= max_input_chars, at most MAX_MESSAGES messages.
  - Output clamp: max_tokens is always set and never above max_output_tokens.
  - Only known-safe fields are forwarded (no streaming, no tools, n=1).
"""
import hmac

MAX_MESSAGES = 50
FORWARD_FIELDS = ("temperature", "top_p", "stop")  # plus messages + max_tokens
DAY_S = 86_400


def real_providers_allowed(auth_header: str | None, s) -> bool:
    if not (s.demo_use_real_providers and s.gateway_api_key):
        return False
    scheme, _, token = (auth_header or "").partition(" ")
    if scheme.lower() != "bearer":
        return False
    return hmac.compare_digest(token.strip(), s.gateway_api_key)  # constant-time


def client_ip(request, trust_proxy: bool) -> str:
    """The caller's IP. X-Forwarded-For is only trusted behind a known proxy,
    otherwise anyone could pick their own IP and dodge the rate limit."""
    if trust_proxy:
        fwd = request.headers.get("x-forwarded-for", "")
        first = fwd.split(",")[0].strip()
        if first:
            return first
    return request.client.host if request.client else "unknown"


async def rate_limit_wait(store, bucket: str, limit: int, now: float) -> int | None:
    """Count one hit in this minute's bucket. Returns seconds to wait if over the limit."""
    minute = int(now // 60)
    count = await store.incr(f"rl:{bucket}:{minute}", ttl_s=120)
    if count > limit:
        return max(1, int(60 - now % 60))
    return None


async def daily_cap_wait(store, cap: int, now: float) -> int | None:
    """Count one request today (UTC). Returns seconds until midnight if the cap is hit."""
    day = int(now // DAY_S)
    count = await store.incr(f"cap:{day}", ttl_s=2 * DAY_S)
    if count > cap:
        return max(1, int(DAY_S - now % DAY_S))
    return None


def _text_len(content) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):  # OpenAI "content parts"
        return sum(len(str(p.get("text", ""))) if isinstance(p, dict) else len(str(p))
                   for p in content)
    return len(str(content or ""))


def clamp_body(body: dict, s) -> tuple[dict | None, str | None]:
    """Return (safe body to forward, None) or (None, error type)."""
    messages = body["messages"]
    if len(messages) > MAX_MESSAGES:
        return None, "too_many_messages"
    total = sum(_text_len(m.get("content")) if isinstance(m, dict) else len(str(m))
                for m in messages)
    if total > s.max_input_chars:
        return None, "input_too_long"

    safe = {"messages": messages}
    for f in FORWARD_FIELDS:
        if f in body:
            safe[f] = body[f]
    asked = body.get("max_tokens") or body.get("max_completion_tokens")
    try:
        asked = int(asked) if asked else s.max_output_tokens
    except (TypeError, ValueError):
        asked = s.max_output_tokens
    safe["max_tokens"] = max(1, min(asked, s.max_output_tokens))
    return safe, None


async def usage(store, ip: str, s, now: float) -> dict:
    """Read-only view of the counters for the UI's status strip (does not count a hit)."""
    used_min = await store.get_json(f"rl:chat:{ip}:{int(now // 60)}") or 0
    today = await store.get_json(f"cap:{int(now // DAY_S)}") or 0
    return {"requests_today": int(today), "daily_cap": s.daily_cap,
            "rate_limit_per_min": s.rate_limit_per_min,
            "rate_limit_left": max(0, s.rate_limit_per_min - int(used_min))}
