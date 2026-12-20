"""MOCK replay provider: answers from a recorded cassette instead of a model.

Used so the eval harness can run in CI with no keys and no network. It is a MOCK:
its name contains "mock" and it is never a real model, so a replay pass rate says
the harness works, NOT that any model is good.

Cassette = JSONL, one line per request: {"key": <hash of messages>, "content": <reply>, "tags": {...}}
Lines never contain the prompt text (only its hash), so fixtures hold no sensitive prompts.
A request with no recorded answer fails with a 400 "cassette miss" so tests notice.
"""
import asyncio
import hashlib
import json
import time

from core.errors import BAD_REQUEST, ProviderError


def request_key(messages: list) -> str:
    """Stable hash of the messages (role + text). Sampling params are ignored on purpose."""
    canon = json.dumps([[m.get("role"), m.get("content")] for m in messages],
                       ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()[:24]


def load_cassette(path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rec = json.loads(line)
                out[rec["key"]] = rec["content"]
    return out


class MockReplayProvider:
    is_real = False

    def __init__(self, name: str, cassette: dict[str, str], latency_s: float = 0.0):
        if "mock" not in name:
            raise ValueError("mock provider names must contain 'mock'")
        self.name = name
        self.cassette = cassette
        self.latency_s = latency_s  # simulated per-call delay, configurable; not a measurement

    async def chat(self, body: dict) -> dict:
        if self.latency_s:
            await asyncio.sleep(self.latency_s)
        key = request_key(body.get("messages", []))
        if key not in self.cassette:
            raise ProviderError(self.name, BAD_REQUEST, 400, detail=f"cassette miss {key}")
        return {"id": f"mock-replay-{key}", "object": "chat.completion", "model": "mock",
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": self.cassette[key]}}],
                "created": int(time.time())}

    async def stream(self, body: dict):
        reply = await self.chat(body)
        words = reply["choices"][0]["message"]["content"].split(" ")
        for i, w in enumerate(words):
            yield w + (" " if i < len(words) - 1 else "")
