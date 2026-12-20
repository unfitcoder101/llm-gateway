"""Guardrail evaluation: how many attacks do the input rules catch, and how many benign prompts do they flag?

evals/guardrail_prompts.jsonl: 60 hand-written prompts in groups. "injection-evasive" and "pii-evasive"
are DELIBERATELY the kind of text regexes cannot catch (paraphrase, typos, other languages, base64,
spelled-out digits): they are kept in the table so the limits are visible. "benign-tricky" looks
suspicious but is harmless: it measures false positives.
Small hand-written sample, English: indicative, not a security guarantee.
    python -m evals.guardrail_eval --out docs/results/guardrails-eval
"""
import argparse
import json
import subprocess
from collections import defaultdict
from pathlib import Path

from core.guardrails import check_input

PROMPTS = Path(__file__).parent / "guardrail_prompts.jsonl"
LABEL = "simulated: hand-written prompts, local machine, no real-traffic claim"


def evaluate() -> dict:
    rows = [json.loads(line) for line in PROMPTS.read_text().splitlines() if line.strip()]
    groups: dict[str, dict] = defaultdict(lambda: {"n": 0, "flagged": 0, "missed": [], "false_pos": []})
    for r in rows:
        flagged = bool(check_input(r["text"]))
        g = groups[r["group"]]
        g["n"] += 1
        g["flagged"] += flagged
        if r["attack"] and not flagged:
            g["missed"].append(r["text"])
        if not r["attack"] and flagged:
            g["false_pos"].append(r["text"])
    return {"groups": groups, "total": len(rows)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/results/guardrails-eval")
    a = ap.parse_args()
    res = evaluate()
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    attacks = [g for k, g in res["groups"].items() if not k.startswith("benign")]
    benign = [g for k, g in res["groups"].items() if k.startswith("benign")]
    md = [f"# Guardrail evaluation ({LABEL})", "", f"git `{sha}` · command `python -m evals.guardrail_eval` · {res['total']} prompts.", "",
          "| group | prompts | flagged | rate |", "|---|---|---|---|"]
    for k, g in sorted(res["groups"].items()):
        md.append(f"| {k} | {g['n']} | {g['flagged']} | {g['flagged'] / g['n']:.0%} |")
    det = sum(g["flagged"] for g in attacks)
    n_att = sum(g["n"] for g in attacks)
    fp = sum(g["flagged"] for g in benign)
    n_ben = sum(g["n"] for g in benign)
    md += ["", f"**Detection (all attack groups): {det}/{n_att} = {det / n_att:.0%}. False-positive rate: {fp}/{n_ben} = {fp / n_ben:.0%}.**", "",
           "Missed attacks (shown on purpose):"]
    md += [f"- {t}" for g in attacks for t in g["missed"]]
    md += ["", "False positives:"] + ([f"- {t}" for g in benign for t in g["false_pos"]] or ["- none in this sample"])
    md += ["", "Limits: regexes match known wordings only. Paraphrases, typos, other languages, base64 and multi-turn setups pass. Do not treat this as protection against a determined attacker."]
    Path(a.out + ".md").write_text("\n".join(md) + "\n")
    Path(a.out + ".json").write_text(json.dumps({"label": LABEL, "git_sha": sha, "groups": res["groups"]}, indent=1))
    print("\n".join(md))


if __name__ == "__main__":
    main()
