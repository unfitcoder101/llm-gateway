"""MOCK provider — not a real LLM.

Returns a canned OpenAI-style reply that starts with "[mock]". It costs nothing,
needs no key, and is what the public demo talks to. Its name must contain
"mock" so it can never be mistaken for a real provider in the UI or logs.
Failures and slowness are injected by the chaos switch (core/chaos.py), not here.
"""
import asyncio
import time


class MockProvider:
    is_real = False

    def __init__(self, name: str = "mock", latency_s: float = 0.05, chunk_delay_s: float = 0.01):
        if "mock" not in name:
            raise ValueError("mock provider names must contain 'mock'")
        self.name = name
        self.latency_s = latency_s  # simulated, configurable; not a measurement
        self.chunk_delay_s = chunk_delay_s  # pause between streamed chunks (simulated)

    def _text(self, body: dict) -> str:
        system = " ".join(str(m.get("content", "")) for m in body.get("messages", [])
                          if isinstance(m, dict) and m.get("role") == "system")
        # Demo markers so the canary demo can have a "good" and a "bad" prompt with no real model.
        if "[mock:json]" in system:
            return '{"answer": "ok", "source": "mock"}'
        if "[mock:bad]" in system:
            return "[mock] Sure! Here is a chatty answer that is not JSON."
        last = next((m.get("content", "") for m in reversed(body.get("messages", []))
                     if isinstance(m, dict)), "")
        return f"[mock] Canned reply from {self.name}. You said: {str(last)[:200]}"

    async def stream(self, body: dict):
        """Yield the canned reply word by word (each yield = one SSE content chunk)."""
        if self.latency_s:
            await asyncio.sleep(self.latency_s)
        words = self._text(body).split(" ")
        for i, w in enumerate(words):
            yield w + (" " if i < len(words) - 1 else "")
            if self.chunk_delay_s:
                await asyncio.sleep(self.chunk_delay_s)

    async def chat(self, body: dict) -> dict:
        if self.latency_s:
            await asyncio.sleep(self.latency_s)
        text = self._text(body)
        return {
            "id": f"mock-{int(time.time() * 1000)}",
            "object": "chat.completion",
            "model": "mock",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": text}}],
        }
