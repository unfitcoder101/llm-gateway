import asyncio

from core.embed import TrigramHashEmbedder
from evals.semantic_eval import PAIRS, similarities, sweep


def test_pair_file_is_balanced_and_sweep_is_monotone():
    sims = asyncio.run(similarities(TrigramHashEmbedder()))
    assert sum(s["same"] for s in sims) == 30 and sum(not s["same"] for s in sims) == 30
    rows = sweep(sims)
    assert PAIRS.exists()
    recalls = [r["recall"] for r in rows]
    wrong = [r["wrong_hit_rate"] for r in rows]
    assert recalls == sorted(recalls, reverse=True) and wrong == sorted(wrong, reverse=True)
