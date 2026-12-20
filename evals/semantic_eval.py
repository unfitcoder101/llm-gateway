"""Semantic-cache threshold sweep: when is "similar" close enough to reuse an answer?

evals/semantic_pairs.jsonl: 30 PARAPHRASE pairs (same question, reuse is correct) and 30 NEAR-MISS
pairs (look alike, different answer: reusing is a WRONG HIT). For each embedder and threshold we
report, with "hit" = cosine >= threshold:
  precision      of the pairs we reuse, how many were truly the same question
  recall         of the true paraphrases, how many we reused (the savings)
  wrong-hit rate near-misses we reused / all near-misses (the harm)
The pairs are hand-written (by the repo author's assistant), 60 in total: a SMALL sample, so the
numbers are indicative, not a guarantee. Pairs are English, short, factual: they do not represent
your traffic. Run:  python -m evals.semantic_eval [--embedder trigram|local] --out docs/results/semantic-sweep
"""
import argparse
import asyncio
import json
import subprocess
from pathlib import Path

from core.embed import Embedder, TrigramHashEmbedder, cosine

PAIRS = Path(__file__).parent / "semantic_pairs.jsonl"
THRESHOLDS = [0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95]
LABEL = "simulated: hand-written pairs, local machine, no real-traffic claim"


async def similarities(embedder) -> list[dict]:
    pairs = [json.loads(line) for line in PAIRS.read_text().splitlines() if line.strip()]
    out = []
    for p in pairs:
        va, vb = await embedder.embed(p["a"]), await embedder.embed(p["b"])
        out.append({**p, "sim": cosine(va, vb)})
    return out


def sweep(sims: list[dict]) -> list[dict]:
    pos = [s for s in sims if s["same"]]
    neg = [s for s in sims if not s["same"]]
    rows = []
    for t in THRESHOLDS:
        tp = sum(s["sim"] >= t for s in pos)
        fp = sum(s["sim"] >= t for s in neg)
        rows.append({"threshold": t, "precision": tp / (tp + fp) if tp + fp else None,
                     "recall": tp / len(pos), "wrong_hit_rate": fp / len(neg), "tp": tp, "fp": fp})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--embedder", default="trigram", choices=["trigram", "local"])
    ap.add_argument("--out", default="docs/results/semantic-sweep")
    a = ap.parse_args()
    emb: Embedder
    if a.embedder == "local":
        from core.embed import LocalSTEmbedder
        emb = LocalSTEmbedder()
    else:
        emb = TrigramHashEmbedder()
    sims = asyncio.run(similarities(emb))
    rows = sweep(sims)
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    pos = sorted(s["sim"] for s in sims if s["same"])
    neg = sorted(s["sim"] for s in sims if not s["same"])
    Path(a.out + f"-{a.embedder}.json").write_text(json.dumps(
        {"label": LABEL, "embedder": emb.name, "git_sha": sha, "command": f"python -m evals.semantic_eval --embedder {a.embedder}",
         "rows": rows, "pairs": sims}, indent=1))
    md = [f"# Semantic cache threshold sweep: {emb.name} ({LABEL})", "",
          f"git `{sha}` · 30 paraphrase + 30 near-miss pairs (small, hand-written sample).",
          f"Paraphrase similarity range {pos[0]:.2f}-{pos[-1]:.2f}; near-miss range {neg[0]:.2f}-{neg[-1]:.2f}.", "",
          "| threshold | precision | recall | wrong-hit rate |", "|---|---|---|---|"]
    for r in rows:
        p = "n/a" if r["precision"] is None else f"{r['precision']:.0%}"
        md.append(f"| {r['threshold']} | {p} | {r['recall']:.0%} | {r['wrong_hit_rate']:.0%} ({r['fp']}/30) |")
    Path(a.out + f"-{a.embedder}.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
