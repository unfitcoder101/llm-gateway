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


def load_items(categories=CATEGORIES, dataset_dir: Path = DATASET_DIR) -> list[dict]:
    items = []
    for cat in categories:
        with open(Path(dataset_dir) / f"{cat}.jsonl", encoding="utf-8") as f:
            items += [json.loads(line) for line in f if line.strip()]
    return items


def apply_variant(messages: list[dict], variant: str) -> list[dict]:
    """Prepend the variant's system message (if any). Baseline returns the messages unchanged."""
    extra = VARIANTS[variant]
    return messages if extra is None else [{"role": "system", "content": extra}, *messages]


def unreviewed_count(items: list[dict]) -> int:
    return sum(1 for it in items if it.get("label_status") != "reviewed")
