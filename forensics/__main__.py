"""Forensics CLI.

    python -m forensics find   --db traces.db [--run RUN_ID] [--json]
    python -m forensics group  --db traces.db
    python -m forensics export --db traces.db [--out evals/candidates.jsonl]
    python -m forensics promote --id cand-xxxx --category factual_qa \\
        --scorer '{"type":"contains","any_of":["paris"]}' --expected paris [--reviewed]
"""
import argparse
import json
import sys
from collections import Counter

from core.trace import TraceStore
from forensics.analyze import analyze_run, group_key
from forensics.export import candidate_for, promote, write_candidates


def render(d) -> str:
    lines = [f"run {d.run_id}: {d.outcome.upper()} ({d.steps} steps)"]
    f = d.first_observed_failure
    if f:
        lines += [f"  FIRST OBSERVED FAILURE (fact): step {f.step} - {f.summary}"]
        for k, v in f.evidence.items():
            lines.append(f"      evidence {k}: {v}")
    for i in d.inferred_causes:
        lines += [f"  INFERRED (not confirmed, confidence={i.confidence}): {i.cause} [step {i.step}]",
                  f"      why: {i.reasoning}"]
    for r in d.recovered:
        lines.append(f"  recovered: {r.summary}")
    return "\n".join(lines)


def _diagnoses(store: TraceStore, run: str | None):
    ids = [run] if run else store.run_ids()
    for rid in ids:
        r = store.get_run(rid)
        if r:
            yield analyze_run(r), r


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="forensics")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("find", "group", "export"):
        p = sub.add_parser(name)
        p.add_argument("--db", default="traces.db")
        p.add_argument("--run")
        if name == "find":
            p.add_argument("--json", action="store_true")
        if name == "export":
            p.add_argument("--out", default="evals/candidates.jsonl")
    p = sub.add_parser("promote")
    p.add_argument("--candidates", default="evals/candidates.jsonl")
    p.add_argument("--id", required=True)
    p.add_argument("--category", required=True)
    p.add_argument("--scorer", required=True, help="JSON scorer spec")
    p.add_argument("--expected", required=True, help="JSON value, or plain text")
    p.add_argument("--reviewed", action="store_true", help="mark label_status reviewed (a human checked it)")
    p.add_argument("--allow-snippet", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "promote":
        try:
            exp = json.loads(a.expected)
        except ValueError:
            exp = a.expected
        item = promote(a.candidates, a.id, a.category, json.loads(a.scorer), exp,
                       a.reviewed, a.allow_snippet)
        print(f"promoted {a.id} -> {item['id']} (label_status={item['label_status']})")
        return 0

    store = TraceStore(a.db)
    results = list(_diagnoses(store, a.run))
    if a.cmd == "find":
        if a.json:
            print(json.dumps([d.to_dict() for d, _ in results], indent=1, default=str))
        else:
            for d, _ in results:
                print(render(d) + "\n")
    elif a.cmd == "group":
        groups = Counter(g for d, _ in results if (g := group_key(d)))
        for g, n in groups.most_common():
            print(f"{n:4d}  {g}")
        print(f"{sum(groups.values())} failed run(s) of {len(results)} in {len(groups)} group(s)")
    elif a.cmd == "export":
        cands = [c for d, r in results if (c := candidate_for(d, r))]
        added = write_candidates(cands, a.out)
        print(f"{len(cands)} failed run(s); {added} new candidate(s) written to {a.out} "
              f"(status needs_human_label)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
