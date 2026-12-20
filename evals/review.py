"""Human review of golden-set labels, one item at a time. Nothing is ever auto-approved.

    python -m evals.review --reviewer "Your Name" [--category factual_qa]
    python -m evals.review --status

For each item still marked `draft` you see the prompt, the scorer and the expected answer, then choose:
  a  accept   the label is right            -> label_status "reviewed" (+ reviewed_by, reviewed_at)
  e  edit     fix the expected answer       -> asks for it (JSON for objects/lists, else text; for
                                               `contains` scorers also the accepted alternatives), then "reviewed"
  r  reject   the item is bad/ambiguous     -> label_status "rejected" + your reason; it is left out of evals
  s  skip     decide later                  (nothing changes)
  q  quit
Only an exact single-letter answer counts; anything else is ignored. End of input quits without approving.
The file is rewritten after each decision (temp file + rename), so stopping at any time loses nothing.
"""
import argparse
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from evals.data import CATEGORIES, DATASET_DIR, load_items, review_share


def _write_atomic(path: Path, rows: list[dict]):
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    os.replace(tmp, path)


def _show(it: dict, out):
    out("-" * 72)
    out(f"{it['id']}   scorer: {json.dumps(it['scorer'])[:200]}")
    for m in it["messages"]:
        out(f"  [{m['role']}] {m['content']}")
    out(f"  expected: {json.dumps(it['expected'], ensure_ascii=False)}   (label_status: {it.get('label_status')})")


def _parse_expected(text: str, current):
    """JSON for structured answers; otherwise plain text. Returns (ok, value)."""
    text = text.strip()
    if isinstance(current, (dict, list)):
        try:
            value = json.loads(text)
        except ValueError:
            return False, None
        return isinstance(value, type(current)), value
    try:
        value = json.loads(text)
        return True, value if isinstance(value, str) else text
    except ValueError:
        return True, text


def review(dataset_dir=DATASET_DIR, input_fn=input, output_fn=print, reviewer: str = "",
           category: str | None = None) -> dict:
    if not reviewer.strip():
        raise ValueError("--reviewer is required: reviews are recorded under your name")
    summary = {"shown": 0, "accepted": 0, "edited": 0, "rejected": 0, "skipped": 0}
    dataset_dir = Path(dataset_dir)
    for cat in ([category] if category else CATEGORIES):
        path = dataset_dir / f"{cat}.jsonl"
        if not path.exists():
            continue
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        for idx, it in enumerate(rows):
            if it.get("label_status") != "draft":
                continue
            summary["shown"] += 1
            _show(it, output_fn)
            while True:
                try:
                    choice = input_fn("[a]ccept [e]dit [r]eject [s]kip [q]uit > ")
                except EOFError:
                    return summary
                stamp = {"reviewed_by": reviewer.strip(), "reviewed_at": datetime.now(UTC).isoformat(timespec="seconds")}
                if choice == "a":
                    rows[idx] = {**it, "label_status": "reviewed", **stamp}
                    summary["accepted"] += 1
                elif choice == "e":
                    try:
                        ok, value = _parse_expected(input_fn("new expected answer > "), it["expected"])
                    except EOFError:
                        return summary
                    if not ok:
                        output_fn("not valid for this item's answer type; item left as draft")
                        continue
                    new = {**it, "expected": value, "label_status": "reviewed", **stamp}
                    if it["scorer"].get("any_of") is not None:
                        try:
                            alts = input_fn("accepted alternatives, comma-separated (blank = just the answer) > ")
                        except EOFError:
                            return summary
                        names = [a.strip() for a in alts.split(",") if a.strip()] or [str(value)]
                        new["scorer"] = {**it["scorer"], "any_of": names}
                    rows[idx] = new
                    summary["edited"] += 1
                elif choice == "r":
                    try:
                        reason = input_fn("reason for rejecting > ").strip()
                    except EOFError:
                        return summary
                    if not reason:
                        output_fn("a reason is required; nothing changed")
                        continue
                    rows[idx] = {**it, "label_status": "rejected", "rejected_reason": reason, **stamp}
                    summary["rejected"] += 1
                elif choice == "s":
                    summary["skipped"] += 1
                    break
                elif choice == "q":
                    return summary
                else:
                    continue                      # anything else is NOT an approval
                _write_atomic(path, rows)
                break
    return summary


def status(dataset_dir=DATASET_DIR) -> str:
    lines = []
    for cat in CATEGORIES:
        items = load_items((cat,), dataset_dir)
        r = review_share(items)
        lines.append(f"{cat:24s} reviewed {r['reviewed']:3d} / {r['total']:3d}  ({r['share']:.0%})")
    allr = review_share(load_items(CATEGORIES, dataset_dir))
    lines.append(f"{'ALL':24s} reviewed {allr['reviewed']:3d} / {allr['total']:3d}  ({allr['share']:.0%})")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reviewer", default="")
    ap.add_argument("--category", choices=CATEGORIES)
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.status:
        print(status())
        return
    if not a.reviewer.strip():
        ap.error("--reviewer is required")
    print(review(reviewer=a.reviewer, category=a.category))
    print(status())


if __name__ == "__main__":
    main()
