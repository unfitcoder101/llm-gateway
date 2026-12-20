"""Response cache: exact match first, then semantic (embedding) match.

What may be cached: only SUCCESSFUL, low-temperature, non-streaming, tool-free answers. Never
errors, never guardrail blocks, never empty replies. A cached answer is only ever served inside the
same NAMESPACE = hash(tenant, feature, trusted-or-public, system prompt, sampling params), so one
tenant can never receive another tenant's answer and a different system prompt never matches.
Bounded: at most `max_entries` (least-recently-used evicted) and each entry expires after `ttl_s`.
The cache lives in this process (one per replica): simple and bounded, but replicas do not share it
(docs/adr/0007).

Semantic hits are RISKY: "capital of France" vs "capital of Spain" are close in many embeddings.
The threshold therefore comes from an evaluation (docs/results/semantic-sweep.md), not a guess.
"""
import hashlib
import json
import time
from collections import OrderedDict
from dataclasses import dataclass

from core.embed import cosine


def cacheable_request(body: dict, max_temperature: float) -> bool:
    temp = body.get("temperature")
    if not isinstance(temp, (int, float)) or temp > max_temperature:
        return False
    if body.get("tools"):
        return False
    return any(m.get("role") != "system" for m in body.get("messages", []) if isinstance(m, dict))


def cacheable_response(response: dict | None) -> bool:
    try:
        choice = response["choices"][0]                          # type: ignore[index]
        return bool((choice["message"].get("content") or "").strip()) and choice.get("finish_reason") != "length"
    except (KeyError, IndexError, TypeError, AttributeError):
        return False


def namespace(tenant: str, feature: str, trusted: bool, body: dict) -> str:
    system = "\n".join(str(m.get("content")) for m in body["messages"] if m.get("role") == "system")
    params = {k: body.get(k) for k in ("temperature", "top_p", "stop", "max_tokens")}
    canon = json.dumps([tenant, feature, trusted, system, params], sort_keys=True, default=str)
    return hashlib.sha256(canon.encode()).hexdigest()[:24]


def user_text(body: dict) -> str:
    return "\n".join(f"{m.get('role')}: {m.get('content')}" for m in body["messages"]
                     if isinstance(m, dict) and m.get("role") != "system")


@dataclass
class Entry:
    ns: str
    key: str
    vector: list[float] | None
    response: dict
    expires: float


class ResponseCache:
    def __init__(self, embedder=None, max_entries: int = 500, ttl_s: float = 3600.0,
                 threshold: float = 0.95, clock=time.time):
        self.embedder, self.max_entries, self.ttl_s = embedder, max_entries, ttl_s
        self.threshold, self.clock = threshold, clock
        self._entries: OrderedDict[str, Entry] = OrderedDict()
        self.stats = {"hit-exact": 0, "hit-semantic": 0, "miss": 0}

    @staticmethod
    def _key(ns: str, text: str) -> str:
        return hashlib.sha256(f"{ns}|{text}".encode()).hexdigest()

    def _expire(self):
        now = self.clock()
        for k in [k for k, e in self._entries.items() if e.expires <= now]:
            del self._entries[k]

    async def lookup(self, ns: str, body: dict) -> tuple[dict | None, str, float]:
        """Returns (response or None, layer 'hit-exact'|'hit-semantic'|'miss', similarity)."""
        self._expire()
        text = user_text(body)
        key = self._key(ns, text)
        if (e := self._entries.get(key)) is not None:
            self._entries.move_to_end(key)
            self.stats["hit-exact"] += 1
            return e.response, "hit-exact", 1.0
        if self.embedder is not None:
            vec = await self.embedder.embed(text)
            best, best_sim = None, -1.0
            for e in self._entries.values():
                if e.ns == ns and e.vector is not None:
                    sim = cosine(vec, e.vector)
                    if sim > best_sim:
                        best, best_sim = e, sim
            if best is not None and best_sim >= self.threshold:
                self._entries.move_to_end(best.key)
                self.stats["hit-semantic"] += 1
                return best.response, "hit-semantic", best_sim
        self.stats["miss"] += 1
        return None, "miss", 0.0

    async def store(self, ns: str, body: dict, response: dict):
        if not cacheable_response(response):
            return
        text = user_text(body)
        key = self._key(ns, text)
        vec = await self.embedder.embed(text) if self.embedder is not None else None
        self._entries[key] = Entry(ns, key, vec, response, self.clock() + self.ttl_s)
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)          # evict least recently used

    def __len__(self) -> int:
        return len(self._entries)
