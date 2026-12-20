"""Versioned prompts with a canary rollout and automatic rollback.

A prompt is a system message registered under (name, version). A rollout sends `percent` % of
traffic to a CANDIDATE version and the rest to the STABLE one. The split is a stable hash of
(prompt name, caller key), so the same caller keeps getting the same variant (no flip-flopping
answers inside one conversation). Each request's outcome (ok / not ok) is recorded per variant.
Rollback rule: once BOTH variants have at least `min_samples` outcomes, run a one-sided two-proportion
z-test of "candidate success rate is lower than stable". If p < alpha the candidate is rolled back:
traffic returns to stable and the reason is recorded.

Honest limits: checking after every request is "peeking", which inflates false-rollback chances
(documented in docs/CONCEPTS.md); `min_samples` and alpha keep it reasonable but this is not a
sequential test. "ok" is whatever the gateway can check cheaply (HTTP success, guardrail pass,
valid JSON when asked), NOT a human judgement of answer quality.
"""
import hashlib
import math
from dataclasses import dataclass, field


def bucket(name: str, key: str) -> float:
    """Stable value in [0, 100) for (name, key)."""
    h = hashlib.sha256(f"{name}:{key}".encode()).digest()
    return int.from_bytes(h[:4], "big") / 2**32 * 100


def two_proportion_p_lower(ok_a: int, n_a: int, ok_b: int, n_b: int) -> float:
    """One-sided p-value for H1: rate_b < rate_a (b = candidate, a = stable), pooled z-test."""
    if n_a == 0 or n_b == 0:
        return 1.0
    pa, pb = ok_a / n_a, ok_b / n_b
    pool = (ok_a + ok_b) / (n_a + n_b)
    se = math.sqrt(pool * (1 - pool) * (1 / n_a + 1 / n_b))
    if se == 0:
        return 1.0 if pb >= pa else 0.0
    z = (pb - pa) / se
    return 0.5 * math.erfc(-z / math.sqrt(2))     # P(Z <= z)


@dataclass
class Rollout:
    name: str
    stable: str
    candidate: str
    percent: float
    status: str = "active"          # active | promoted | rolled_back
    reason: str = ""
    stats: dict = field(default_factory=dict)   # version -> [n, ok]

    def rate(self, v: str) -> float | None:
        n, ok = self.stats.get(v, [0, 0])
        return ok / n if n else None


class PromptRegistry:
    def __init__(self, min_samples: int = 30, alpha: float = 0.001):
        self.versions: dict[str, dict[str, str]] = {}
        self.rollouts: dict[str, Rollout] = {}
        self.min_samples, self.alpha = min_samples, alpha

    def register(self, name: str, version: str, text: str):
        self.versions.setdefault(name, {})[version] = text

    def start_rollout(self, name: str, stable: str, candidate: str, percent: float) -> Rollout:
        for v in (stable, candidate):
            if v not in self.versions.get(name, {}):
                raise KeyError(f"unknown prompt version {name}:{v}")
        r = Rollout(name, stable, candidate, max(0.0, min(100.0, percent)))
        self.rollouts[name] = r
        return r

    def known(self, name: str) -> bool:
        return name in self.versions

    def choose(self, name: str, key: str) -> tuple[str, str]:
        """(version, system prompt text) for this caller."""
        r = self.rollouts.get(name)
        if r is None:
            version = sorted(self.versions[name])[-1]          # no rollout: newest by name
        elif r.status == "active" and bucket(name, key) < r.percent:
            version = r.candidate
        elif r.status == "promoted":
            version = r.candidate
        else:
            version = r.stable
        return version, self.versions[name][version]

    def record(self, name: str, version: str, ok: bool) -> Rollout | None:
        r = self.rollouts.get(name)
        if r is None:
            return None
        n, good = r.stats.setdefault(version, [0, 0])
        r.stats[version] = [n + 1, good + (1 if ok else 0)]
        if r.status == "active" and version == r.candidate:
            self._maybe_rollback(r)
        return r

    def _maybe_rollback(self, r: Rollout):
        ns, oks = r.stats.get(r.stable, [0, 0])
        nc, okc = r.stats.get(r.candidate, [0, 0])
        if ns < self.min_samples or nc < self.min_samples:
            return
        p = two_proportion_p_lower(oks, ns, okc, nc)
        if p < self.alpha:
            r.status, r.percent = "rolled_back", 0.0
            r.reason = (f"candidate ok-rate {okc / nc:.0%} ({okc}/{nc}) is lower than stable "
                        f"{oks / ns:.0%} ({oks}/{ns}); one-sided p={p:.4f} < {self.alpha}")

    def promote(self, name: str):
        r = self.rollouts[name]
        r.status, r.percent, r.reason = "promoted", 100.0, "promoted manually"

    def snapshot(self) -> list[dict]:
        out = []
        for r in self.rollouts.values():
            out.append({"prompt": r.name, "stable": r.stable, "candidate": r.candidate, "percent": r.percent,
                        "status": r.status, "reason": r.reason,
                        "variants": {v: {"n": n, "ok": ok, "ok_rate": (ok / n if n else None)}
                                     for v, (n, ok) in r.stats.items()},
                        "min_samples": self.min_samples, "alpha": self.alpha})
        return out
