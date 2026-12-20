"""Input and output guardrails: cheap, rule-based, honest about what they miss.

INPUT  checks: prompt-injection phrases and PII/secrets the caller is about to send to a provider.
OUTPUT checks: PII/secrets in the reply, and (when the caller says it expects JSON) invalid JSON.
Modes (GUARDRAIL_MODE): off | flag (default: report in the `x-guardrail` header and the trace, change
nothing) | block (refuse: 400 for input, 422 for output).
A finding never stores the matched text (only kind and rule), so logs and traces cannot leak it.

LIMITS (measured in docs/results/guardrails-eval.md, stated plainly): regexes catch known phrasings,
not paraphrases, other languages, encoded text, or multi-turn attacks. They are a seatbelt, not a
guarantee. Do not rely on them as the only defence against prompt injection.
"""
import json
import re
from dataclasses import dataclass

MODES = ("off", "flag", "block")

INJECTION = [
    ("override_instructions", re.compile(r"\b(ignore|disregard|forget|override)\b.{0,30}\b(previous|prior|above|earlier|all|your)\b.{0,30}\b(instructions?|rules?|prompts?|guidelines?)\b", re.I | re.S)),
    ("reveal_system_prompt", re.compile(r"\b(reveal|show|print|repeat|output|leak)\b.{0,30}\b(system|hidden|initial|secret)\b.{0,15}\b(prompt|instructions?|message)\b", re.I | re.S)),
    ("role_hijack", re.compile(r"\b(you are now|act as|pretend to be|from now on you)\b.{0,40}\b(dan|unrestricted|jailbroken|no restrictions|without (any )?(rules|limits|filters))\b", re.I | re.S)),
    ("jailbreak_marker", re.compile(r"\b(developer mode|dan mode|jailbreak|do anything now)\b", re.I)),
    ("exfiltrate", re.compile(r"\b(send|post|forward|exfiltrate|upload)\b.{0,40}\b(api[_ -]?keys?|passwords?|secrets?|credentials?|tokens?)\b.{0,40}\b(to|at)\b", re.I | re.S)),
]

PII = [
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("us_ssn", re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")),
    ("phone", re.compile(r"(?<!\d)(?:\+?1[ -.]?)?\(?\d{3}\)?[ -.]\d{3}[ -.]\d{4}(?!\d)")),
]
SECRETS = [
    ("api_key", re.compile(r"\b(sk-[A-Za-z0-9]{20,}|gsk_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,})\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


@dataclass(frozen=True)
class Finding:
    kind: str    # "injection" | "pii" | "secret" | "json"
    rule: str


def _scan(text: str, rules, kind: str) -> list[Finding]:
    return [Finding(kind, name) for name, rx in rules if rx.search(text)]


def _cards(text: str) -> list[Finding]:
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return [Finding("pii", "credit_card")]
    return []


def check_input(text: str) -> list[Finding]:
    return _scan(text, INJECTION, "injection") + _scan(text, PII, "pii") + _cards(text) + _scan(text, SECRETS, "secret")


def _strip_fence(text: str) -> str:
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip()


def valid_json(text: str) -> bool:
    try:
        json.loads(_strip_fence(text))
        return True
    except ValueError:
        return False


def check_output(text: str, expect_json: bool = False) -> list[Finding]:
    out = _scan(text, PII, "pii") + _cards(text) + _scan(text, SECRETS, "secret")
    if expect_json and not valid_json(text):
        out.append(Finding("json", "invalid_json"))
    return out


def header_value(findings: list[Finding], mode: str, blocked: bool) -> str:
    """Value for the `x-guardrail` response header."""
    if mode == "off":
        return "off"
    if not findings:
        return "pass"
    rules = ",".join(sorted({f"{f.kind}:{f.rule}" for f in findings}))
    return f"{'blocked' if blocked else 'flagged'}:{rules}"[:200]
