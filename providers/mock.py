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

    def __init__(self, name: str = "mock", latency_s: float = 0.05):
        if "mock" not in name:
            raise ValueError("mock provider names must contain 'mock'")
        self.name = name
        self.latency_s = latency_s  # simulated, configurable; not a measurement

    async def chat(self, body: dict) -> dict:
        if self.latency_s:
            await asyncio.sleep(self.latency_s)
        last = next((m.get("content", "") for m in reversed(body.get("messages", []))
                     if isinstance(m, dict)), "")
        text = f"[mock] Canned reply from {self.name}. You said: {str(last)[:200]}"
        return {
            "id": f"mock-{int(time.time() * 1000)}",
            "object": "chat.completion",
            "model": "mock",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": text}}],
        }
