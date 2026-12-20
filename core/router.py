"""Cost-aware routing: send easy prompts to the cheap tier and hard ones to the strong tier.

Modes (settings.routing_mode, or a per-request `x-routing` header):
  off         keep the configured provider order (default; behaviour of slices 1-11)
  cheap       cheap tier first            strong      strong tier first
  complexity  heuristic score decides     ml          the offline-trained classifier decides
  cascade     try the cheap tier, VALIDATE the reply, escalate to the strong tier if it looks bad
In every mode providers of the other tier stay in the list as failover, so routing never makes the
gateway less available. The reason for each decision is returned and sent as `x-routing-reason`.

Cascade tradeoff: an escalation costs the cheap call PLUS the strong call, and validation can only
catch what is checkable (empty, truncated, invalid JSON, refusal), not a fluent wrong answer.
"""
import json
import re
from dataclasses import dataclass, field

from core.catalog import tier_of
from ml.features import featurize, message_text

MODES = ("off", "cheap", "strong", "complexity", "ml", "cascade")
REFUSAL = re.compile(r"\b(i cannot|i can't|i'm unable|as an ai)\b", re.I)


def complexity(messages: list) -> float:
    """0 (trivial) .. 1 (hard). A transparent hand-weighted score; see ml/features.py."""
    f = dict(zip(["chars", "msgs", "digits", "code", "json", "q", "constraints", "lines", "reasoning", "wl"],
                 featurize(messages), strict=True))
    import math
    chars = math.expm1(f["chars"])
    score = (0.35 * min(chars / 1500, 1) + 0.15 * f["code"] + 0.15 * f["json"]
             + 0.15 * min(f["constraints"] / 3, 1) + 0.10 * min(f["reasoning"] / 2, 1)
             + 0.10 * min(f["q"] / 3, 1))
    return round(min(score, 1.0), 3)


@dataclass
class Plan:
    providers: list
    reason: str
    mode: str
    cascade: bool = False
    cheap: list = field(default_factory=list)
    strong: list = field(default_factory=list)


def _order(providers: list, first: str) -> list:
    return [p for p in providers if tier_of(p.name) == first] + \
           [p for p in providers if tier_of(p.name) != first]


class Router:
    def __init__(self, mode: str = "off", threshold: float = 0.35, ml=None, ml_threshold: float = 0.6):
        if mode not in MODES:
            raise ValueError(f"routing mode must be one of {MODES}")
        self.mode, self.threshold, self.ml, self.ml_threshold = mode, threshold, ml, ml_threshold

    def plan(self, providers: list, body: dict, override: str | None = None) -> Plan:
        mode = override if override in MODES else self.mode
        msgs = body["messages"]
        cheap = [p for p in providers if tier_of(p.name) == "cheap"]
        strong = [p for p in providers if tier_of(p.name) == "strong"]
        if mode == "off" or not cheap or not strong:
            why = "routing off" if mode == "off" else f"{mode}: only one tier configured"
            return Plan(providers, why, mode)
        if mode == "cheap":
            return Plan(_order(providers, "cheap"), "forced cheap tier", mode)
        if mode == "strong":
            return Plan(_order(providers, "strong"), "forced strong tier", mode)
        if mode == "cascade":
            return Plan(_order(providers, "cheap"), "cascade: cheap first, validate, escalate if invalid",
                        mode, cascade=True, cheap=cheap, strong=strong)
        if mode == "ml" and self.ml is not None:
            p = self.ml.p_cheap_ok(msgs)
            tier = "cheap" if p >= self.ml_threshold else "strong"
            return Plan(_order(providers, tier), f"ml: P(cheap ok)={p:.2f} "
                        f"{'>=' if tier == 'cheap' else '<'} {self.ml_threshold} -> {tier}", mode)
        score = complexity(msgs)
        tier = "cheap" if score < self.threshold else "strong"
        return Plan(_order(providers, tier), f"complexity={score} "
                    f"{'<' if tier == 'cheap' else '>='} {self.threshold} -> {tier}", mode)


def validate_reply(body: dict, content: str, finish_reason: str | None) -> tuple[bool, str]:
    """Cheap checks that decide whether a cascade should escalate. (ok, reason-if-not)"""
    if not (content or "").strip():
        return False, "empty"
    if finish_reason == "length":
        return False, "truncated"
    if REFUSAL.search(content[:200]):
        return False, "refusal"
    if re.search(r"\bjson\b", message_text(body["messages"]), re.I):
        try:
            json.loads(_strip_fence(content))
        except ValueError:
            # tolerate prose around a JSON object, as the eval parser does
            if not (content.find("{") != -1 and _loads_slice(content)):
                return False, "invalid_json"
    return True, ""


def _strip_fence(text: str) -> str:
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip()


def _loads_slice(text: str) -> bool:
    try:
        json.loads(text[text.find("{"):text.rfind("}") + 1])
        return True
    except ValueError:
        return False
