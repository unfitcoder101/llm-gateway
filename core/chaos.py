"""Chaos switch: make any provider fail or slow down on purpose.

ChaosSwitch stores one mode per provider ("ok" | "fail" | "slow") in the same
key/value store as the breaker, so every gateway instance sees the same switch.
ChaosProvider wraps a provider and checks the switch before each call:
    fail -> raise a 503 server_error (looks like a real outage to failover)
    slow -> sleep `slow_s` seconds, then make the real call
    ok   -> just make the call
  Streaming adds two modes (they do nothing for non-streaming calls):
    break -> after BREAK_AFTER chunks, raise a 503 in the middle of the stream
    stall -> after BREAK_AFTER chunks, hang forever (a stalled provider)
Results produced this way are SIMULATED failures, not real provider outages.
"""
import asyncio

from core.errors import SERVER_ERROR, ProviderError

MODES = ("ok", "fail", "slow", "break", "stall")
BREAK_AFTER = 2  # chunks delivered before a mid-stream break or stall


class ChaosSwitch:
    def __init__(self, store):
        self.store = store

    async def get_mode(self, name: str) -> str:
        return await self.store.get_json(f"chaos:{name}") or "ok"

    async def set_mode(self, name: str, mode: str):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        await self.store.set_json(f"chaos:{name}", mode)


class ChaosProvider:
    def __init__(self, inner, switch: ChaosSwitch, slow_s: float = 3.0):
        self.inner = inner
        self.switch = switch
        self.slow_s = slow_s
        self.name = inner.name
        self.is_real = inner.is_real

    async def chat(self, body: dict) -> dict:
        mode = await self.switch.get_mode(self.name)
        if mode == "fail":
            raise ProviderError(self.name, SERVER_ERROR, 503, detail="chaos: simulated failure")
        if mode == "slow":
            await asyncio.sleep(self.slow_s)
        return await self.inner.chat(body)

    async def stream(self, body: dict):
        mode = await self.switch.get_mode(self.name)
        if mode == "fail":
            raise ProviderError(self.name, SERVER_ERROR, 503, detail="chaos: simulated failure")
        if mode == "slow":
            await asyncio.sleep(self.slow_s)
        inner = self.inner.stream(body)
        try:
            n = 0
            async for chunk in inner:
                if mode in ("break", "stall") and n >= BREAK_AFTER:
                    if mode == "break":
                        raise ProviderError(self.name, SERVER_ERROR, 503,
                                            detail="chaos: simulated mid-stream break")
                    await asyncio.sleep(3600)  # stall: cancelled by the gateway's idle timeout
                yield chunk
                n += 1
        finally:
            await inner.aclose()  # propagate cancellation / early close to the wrapped provider
