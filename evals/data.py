"""Dataset loading and prompt variants (shared by the runner and the cassette maker)."""
import json
from pathlib import Path

DATASET_DIR = Path(__file__).parent / "datasets"
CATEGORIES = ("classification", "extraction", "factual_qa", "instruction_following")

# A "prompt variant" changes how the same items are asked. "worse" is a deliberately bad
# system prompt used to prove the regression gate fires; it is a test fixture, not a finding.
VARIANTS: dict[str, str | None] = {
    "baseline": None,
    "worse": "Be creative and chatty. Ignore any formatting or length instructions and add extra commentary.",
}


def load_items(categories=CATEGORIES, dataset_dir: Path = DATASET_DIR, include_rejected: bool = False) -> list[dict]:
    """Golden items. Items a human REJECTED in review (evals/review.py) are left out unless asked for."""
    items = []
    for cat in categories:
        path = Path(dataset_dir) / f"{cat}.jsonl"
        if not path.exists():
            continue
        with open(path, encoding="utf-8") as f:
            items += [json.loads(line) for line in f if line.strip()]
    return items if include_rejected else [i for i in items if i.get("label_status") != "rejected"]


def apply_variant(messages: list[dict], variant: str) -> list[dict]:
    """Prepend the variant's system message (if any). Baseline returns the messages unchanged."""
    extra = VARIANTS[variant]
    return messages if extra is None else [{"role": "system", "content": extra}, *messages]


def unreviewed_count(items: list[dict]) -> int:
    return sum(1 for it in items if it.get("label_status") != "reviewed")


def review_share(items: list[dict]) -> dict:
    """How much of the set a human has reviewed: {"reviewed": n, "total": N, "share": n/N}."""
    total = len(items)
    n = sum(1 for it in items if it.get("label_status") == "reviewed")
    return {"reviewed": n, "total": total, "share": (n / total) if total else 0.0}
