"""Model catalog: which provider/model is cheap or strong, and what each costs.

!!! Prices are CONFIG VALUES (USD per 1 million tokens), illustrative placeholders. VERIFY BEFORE
QUOTING against the provider's pricing page. Nothing here is a quote. !!!
Mock providers cost 0 (they are free canned replies). For routing experiments we also use
tier-equivalent prices (what a cheap/strong model WOULD cost) so cost comparisons mean something.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ModelInfo:
    provider: str
    model: str
    tier: str            # "cheap" | "strong"
    in_per_m: float      # USD per 1M input tokens (config, verify before quoting)
    out_per_m: float     # USD per 1M output tokens (config, verify before quoting)


CATALOG: list[ModelInfo] = [
    ModelInfo("groq", "llama-3.1-8b-instant", "cheap", 0.05, 0.08),
    ModelInfo("gemini", "gemini-2.5-flash", "strong", 0.30, 2.50),
]

# What a cheap / strong model would cost, used to price MOCK traffic in routing experiments.
TIER_EQUIVALENT = {"cheap": (0.05, 0.08), "strong": (0.30, 2.50)}


def tier_of(provider_name: str) -> str:
    """Tier of a provider by name. Mocks: names containing 'strong' (or mock-b) are strong, the rest cheap."""
    for m in CATALOG:
        if m.provider == provider_name:
            return m.tier
    n = provider_name.lower()
    return "strong" if ("strong" in n or n.endswith("-b")) else "cheap"


def tier_equivalent_cost(tier: str, tokens_in: int, tokens_out: int) -> float:
    pin, pout = TIER_EQUIVALENT[tier]
    return (tokens_in * pin + tokens_out * pout) / 1_000_000
