"""Prompt features shared by the heuristic router, the offline trainer and gateway inference.

Pure Python on purpose: the gateway image has no torch and no numpy. Every feature is cheap to
compute and easy to explain, which is also what lets you read why the router chose a tier.
"""
import math
import re

FEATURE_NAMES = ["log_chars", "n_messages", "digit_ratio", "has_code", "mentions_json",
                 "n_questions", "n_constraints", "n_lines", "reasoning_words", "avg_word_len"]
_CONSTRAINT = re.compile(r"\b(exactly|at most|at least|only|without|no more|must|do not|don't|never)\b", re.I)
_REASONING = re.compile(r"\b(why|explain|step by step|analy[sz]e|prove|compare|derive|justify|trade-?off)\b", re.I)


def message_text(messages: list) -> str:
    parts = []
    for m in messages:
        c = m.get("content") if isinstance(m, dict) else m
        if isinstance(c, list):
            c = " ".join(str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in c)
        parts.append(str(c or ""))
    return "\n".join(parts)


def featurize(messages: list) -> list[float]:
    text = message_text(messages)
    words = text.split()
    chars = max(1, len(text))
    return [
        math.log1p(len(text)),
        float(len(messages)),
        sum(c.isdigit() for c in text) / chars,
        1.0 if ("```" in text or re.search(r"\b(def|function|class|import|SELECT)\b", text)) else 0.0,
        1.0 if re.search(r"\bjson\b|\bschema\b", text, re.I) else 0.0,
        float(text.count("?")),
        float(len(_CONSTRAINT.findall(text))),
        float(text.count("\n")),
        float(len(_REASONING.findall(text))),
        sum(len(w) for w in words) / max(1, len(words)),
    ]
