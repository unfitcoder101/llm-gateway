"""Token and cost estimates (prices come from core/catalog.py).

Prices live in CONFIG (`core/catalog.py`), in USD per 1M tokens. They are placeholders to
show the mechanism and are NOT quotes: verify against the provider's pricing page
before quoting any cost. The mock provider is always free.
Token counts use the provider's `usage` when present, else ~4 characters per token
(an estimate, flagged as such).
"""
from core.catalog import CATALOG

# model name -> (tier, input USD / 1M tokens, output USD / 1M tokens). Built from the catalog.
MODEL_PRICES: dict[str, tuple[str, float, float]] = {
    "mock": ("cheap", 0.0, 0.0),
    **{m.model: (m.tier, m.in_per_m, m.out_per_m) for m in CATALOG},
}


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def usage_of(response: dict | None, prompt: str, completion: str) -> tuple[int, int, bool]:
    """(tokens_in, tokens_out, estimated?)"""
    u = (response or {}).get("usage") or {}
    if isinstance(u.get("prompt_tokens"), int) and isinstance(u.get("completion_tokens"), int):
        return u["prompt_tokens"], u["completion_tokens"], False
    return estimate_tokens(prompt), estimate_tokens(completion), True


def cost_usd(model: str, tokens_in: int, tokens_out: int) -> float:
    _, pin, pout = MODEL_PRICES.get(model, ("unknown", 0.0, 0.0))
    return round((tokens_in * pin + tokens_out * pout) / 1_000_000, 8)
