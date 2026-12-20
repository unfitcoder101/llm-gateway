"""Build the SYNTHETIC replay cassette used by CI.

For every golden item and every prompt variant we write a scripted reply: usually a
correct answer, sometimes a deliberately wrong one. The wrong-answer rate depends on the
variant (baseline 12%, worse 45%) and is chosen by a seeded hash, so the file is
reproducible. These are NOT model outputs. They exist so the harness, scorers, report and
regression gate can be tested end to end without keys. They say nothing about real quality.

Usage: python -m evals.make_cassettes  (writes evals/cassettes/synthetic.jsonl)
"""
import hashlib
import json
from pathlib import Path

from evals.data import VARIANTS, apply_variant, load_items
from providers.replay import request_key

WRONG_RATE = {"baseline": 0.12, "worse": 0.45}
OUT = Path(__file__).parent / "cassettes" / "synthetic.jsonl"


def _roll(item_id: str, variant: str, seed: int) -> float:
    h = hashlib.sha256(f"{seed}:{variant}:{item_id}".encode()).digest()
    return int.from_bytes(h[:4], "big") / 2**32


def correct_reply(item: dict) -> str:
    t, exp = item["scorer"]["type"], item["expected"]
    if t == "exact":
        return str(exp)
    if t == "contains":
        return f"The answer is {item['scorer'].get('any_of', [exp])[0]}."
    if t == "extraction":
        return json.dumps(exp)
    if t == "constraints":
        return _compliant(item["scorer"]["checks"], item)
    return str(exp)


def wrong_reply(item: dict) -> str:
    t = item["scorer"]["type"]
    if t == "exact":
        return "neutral" if item["expected"] != "neutral" else "positive"
    if t == "contains":
        return "I am not sure about that."
    if t == "extraction":
        return "Sorry, I could not find those fields." if len(item["id"]) % 2 else \
            json.dumps({**item["expected"], "amount": "unknown"})
    return "SURE! HERE IS A LONG ANSWER WITH MANY WORDS THAT BREAKS EVERY RULE YOU GAVE ME, ok?"


def _compliant(checks: list[dict], item: dict) -> str:
    names = {next(iter(c)): next(iter(c.values())) for c in checks}
    if "line_count" in names:
        return "\n".join(f"- tip number {i}" for i in range(names["line_count"]))
    if "word_count" in names:
        return " ".join(["calm"] * names["word_count"])
    if "contains_all" in names:
        return f"a {names['contains_all'][0]} day"
    if "starts_with" in names:
        return "Sure, that is fine."
    if "ends_with" in names:
        return "what a day!"
    if "forbid_chars" in names:
        return "a big cat sat"
    return "a small calm sky"  # lowercase / max_words


def build(seed: int = 7) -> list[dict]:
    recs, seen = [], set()
    for item in load_items():
        for variant in VARIANTS:
            msgs = apply_variant(item["messages"], variant)
            key = request_key(msgs)
            if key in seen:
                continue
            seen.add(key)
            wrong = _roll(item["id"], variant, seed) < WRONG_RATE[variant]
            recs.append({"key": key, "content": wrong_reply(item) if wrong else correct_reply(item),
                         "tags": {"item": item["id"], "variant": variant, "synthetic": True}})
    return recs


def main():
    recs = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(json.dumps(r) + "\n" for r in recs))
    print(f"wrote {len(recs)} synthetic cassette entries to {OUT}")


if __name__ == "__main__":
    main()
