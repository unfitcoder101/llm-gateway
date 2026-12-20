"""Redaction helpers: keep prompts out of traces, candidates and logs.

Rule: a trace stores a hash and a SHORT redacted snippet of the prompt. Full text is
stored only when the operator sets TRACE_STORE_FULL_PROMPTS=true. Redaction is
pattern-based, so it is best effort: it will miss PII it has no pattern for.
"""
import hashlib
import re

# Order matters: longer / more specific patterns first.
_PATTERNS = [
    (re.compile(r"(?:gsk_|sk-|AIza|ghp_|AKIA)[A-Za-z0-9_\-]{12,}"), "[KEY]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[EMAIL]"),
    (re.compile(r"\b(?:\+?\d[\d\s().-]{8,}\d)\b"), "[NUMBER]"),
    (re.compile(r"\b\d{6,}\b"), "[NUMBER]"),
]
SNIPPET_CHARS = 80


def redact(text: str) -> str:
    for pat, repl in _PATTERNS:
        text = pat.sub(repl, text)
    return text


def prompt_text(messages: list) -> str:
    """All message text joined, for hashing and snippets."""
    parts = []
    for m in messages:
        if not isinstance(m, dict):
            parts.append(str(m))
            continue
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in c)
        parts.append(f"{m.get('role', '?')}: {c or ''}")
    return "\n".join(parts)


def prompt_hash(messages: list) -> str:
    return hashlib.sha256(prompt_text(messages).encode()).hexdigest()[:16]


def snippet(messages: list, n: int = SNIPPET_CHARS) -> str:
    one_line = " ".join(prompt_text(messages).split())
    return redact(one_line)[:n]
