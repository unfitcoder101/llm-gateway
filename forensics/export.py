"""Turn real failures into regression-test candidates (and promote reviewed ones).

A candidate is NOT a test yet: it has no expected answer. It sits in evals/candidates.jsonl
with status "needs_human_label" until a person supplies the expected result via `promote`.
All text is passed through core.redact first. If the trace only kept a hash and an 80-char
snippet (the default), the candidate is marked snippet_only and `promote` refuses it, because a
truncated prompt makes a misleading test.
"""
import hashlib
import json
from pathlib import Path

from core.redact import redact
from forensics.analyze import Diagnosis, group_key

DATASETS = Path("evals/datasets")


def candidate_for(d: Diagnosis, run: dict) -> dict | None:
    f = d.first_observed_failure
    if f is None:
        return None
    step = next((s for s in run["steps"] if s["step"] == f.step), run["steps"][0])
    full = step.get("prompt_full")
    cid = "cand-" + hashlib.sha256(f"{run['run_id']}:{f.step}".encode()).hexdigest()[:10]
    return {
        "id": cid, "status": "needs_human_label",
        "source_run": run["run_id"], "step": f.step,
        "failure_group": group_key(d),
        "observed": {"kind": f.kind, "summary": redact(f.summary)},
        "inferred_causes": [{"cause": redact(i.cause), "confidence": i.confidence,
                             "status": i.status, "confirmed": i.confirmed} for i in d.inferred_causes],
        "prompt": redact(full) if full else redact(step.get("prompt_snippet") or ""),
        "snippet_only": full is None,
        "prompt_hash": step.get("prompt_hash"),
        "expected": None,
    }


def write_candidates(cands: list[dict], path: str) -> int:
    """Append new candidates (by id); existing ones keep their status. Returns number added."""
    p = Path(path)
    existing = {}
    if p.exists():
        for line in p.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                existing[rec["id"]] = rec
    added = 0
    for c in cands:
        if c["id"] not in existing:
            existing[c["id"]] = c
            added += 1
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in existing.values()))
    return added


def promote(path: str, cand_id: str, category: str, scorer: dict, expected,
            reviewed: bool = False, allow_snippet: bool = False,
            dataset_dir: Path = DATASETS) -> dict:
    """Move one candidate into a golden dataset. Needs a human-supplied scorer and expectation."""
    p = Path(path)
    recs = [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
    cand = next((r for r in recs if r["id"] == cand_id), None)
    if cand is None:
        raise ValueError(f"no candidate {cand_id}")
    if cand["status"] == "promoted":
        raise ValueError(f"{cand_id} already promoted")
    if cand["snippet_only"] and not allow_snippet:
        raise ValueError("candidate holds only a truncated prompt snippet; re-run with "
                         "TRACE_STORE_FULL_PROMPTS=true or pass --allow-snippet")
    target = Path(dataset_dir) / f"{category}.jsonl"
    n = sum(1 for _ in target.open()) if target.exists() else 0
    item = {"id": f"{category}-{n + 1:03d}", "category": category,
            "messages": [{"role": "user", "content": cand["prompt"]}],
            "scorer": scorer, "expected": expected,
            "label_status": "reviewed" if reviewed else "draft",
            "source": f"promoted from {cand_id} (run {cand['source_run']})"}
    with target.open("a") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
    cand["status"], cand["promoted_to"] = "promoted", item["id"]
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs))
    return item
