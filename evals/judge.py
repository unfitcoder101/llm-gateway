"""LLM-as-judge scoring. SEPARATE from the deterministic scorers.

Known biases to keep in mind (see docs/EVALS.md):
  - self-preference: a model tends to rate its own style higher. So the judge provider
    must differ from the provider being tested; the runner enforces this using x-served-by.
  - position / verbosity bias: judges favour longer or first-listed answers. We judge ONE
    answer at a time on a fixed rubric and ask for a single word.
  - judges can be wrong: we measure agreement with a small hand-labelled calibration set
    (evals/judge_calibration.jsonl) and report it next to any judge score.
The calibration labels are drafts written by the assistant; the owner should review them.
"""
import json
import re

RUBRIC = ("You are a strict grader. Given a question and an answer, reply with exactly one word: "
          "GOOD if the answer is correct and responsive, otherwise BAD.")


def judge_messages(question: str, answer: str) -> list[dict]:
    return [{"role": "system", "content": RUBRIC},
            {"role": "user", "content": f"Question: {question}\n\nAnswer: {answer}\n\nGrade:"}]


def parse_verdict(text: str) -> bool | None:
    """True=GOOD, False=BAD, None if the judge did not follow the format."""
    m = re.search(r"\b(GOOD|BAD)\b", text.upper())
    return None if not m else m.group(1) == "GOOD"


def load_calibration(path: str = "evals/judge_calibration.jsonl") -> list[dict]:
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def agreement(truth: list[bool], judged: list[bool | None]) -> dict:
    """Accuracy and Cohen's kappa of the judge against hand labels (unparseable counts as wrong)."""
    n = len(truth)
    pairs = [(t, j) for t, j in zip(truth, judged, strict=True)]
    acc = sum(1 for t, j in pairs if j is t) / n
    p_true = sum(truth) / n
    p_judge = sum(1 for j in judged if j is True) / n
    expected = p_true * p_judge + (1 - p_true) * (1 - p_judge)
    kappa = 0.0 if expected == 1 else (acc - expected) / (1 - expected)
    return {"n": n, "accuracy": round(acc, 3), "kappa": round(kappa, 3),
            "unparseable": sum(1 for j in judged if j is None)}


class SameProviderError(RuntimeError):
    """The judge was served by the same provider as the system under test."""


async def judge_one(client, question: str, answer: str, tested_provider: str | None,
                    request_id: str, headers: dict | None = None) -> bool | None:
    """Ask the judge gateway to grade one answer. Refuses to use the tested provider as judge."""
    r = await client.post("/v1/chat/completions", json={
        "messages": judge_messages(question, answer), "temperature": 0, "max_tokens": 5},
        headers={"x-tenant": "eval", "x-feature": "eval-judge", "x-request-id": request_id,
                 **(headers or {})})
    if r.status_code != 200:
        return None
    if tested_provider and r.headers.get("x-served-by") == tested_provider:
        raise SameProviderError(
            f"judge was served by {tested_provider}, the provider under test: self-preference bias")
    return parse_verdict(r.json()["choices"][0]["message"]["content"] or "")


async def judge_report(client, items: list[dict], results: list[dict], calibration: list[dict],
                       headers: dict | None = None) -> dict:
    """Judge every passing-or-failing answer, and measure the judge on the calibration set.
    Reported SEPARATELY from deterministic pass rates."""
    by_id = {it["id"]: it for it in items}
    verdicts = {}
    for r in results:
        if r["status"] != 200:
            continue
        q = by_id[r["id"]]["messages"][-1]["content"]
        verdicts[r["id"]] = await judge_one(client, q, r["response"], r["served_by"],
                                            f"judge-{r['id']}", headers)
    cal = [await judge_one(client, c["question"], c["answer"], None, f"cal-{i}", headers)
           for i, c in enumerate(calibration)]
    good = [v for v in verdicts.values() if v is True]
    return {"judged": len(verdicts), "judge_good_rate": round(len(good) / max(1, len(verdicts)), 4),
            "unparseable": sum(1 for v in verdicts.values() if v is None),
            "calibration": agreement([c["label"] for c in calibration], cal),
            "note": "LLM-judge scores are separate from deterministic pass rates; see docs/EVALS.md"}
