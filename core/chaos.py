"""Chaos switch: make any provider fail or slow down on purpose.

ChaosSwitch stores one mode per provider ("ok" | "fail" | "slow") in the same
key/value store as the breaker, so every gateway instance sees the same switch.
ChaosProvider wraps a provider and checks the switch before each call:
    fail -> raise a 503 server_error (looks like a real outage to failover)
    slow -> sleep `slow_s` seconds, then make the real call
    ok   -> just make the call
  flaky -> every 3rd call to this provider (counted per process) fails with a 503; the rest work
  garble -> the call "works" (HTTP 200) but the reply is not valid JSON/text anyone asked for
            (simulates a model returning junk; the gateway cannot see this as an error)
  Streaming adds two modes (they do nothing for non-streaming calls):
    break -> after BREAK_AFTER chunks, raise a 503 in the middle of the stream
    stall -> after BREAK_AFTER chunks, hang forever (a stalled provider)
Results produced this way are SIMULATED failures, not real provider outages.
"""
import asyncio

from core.errors import SERVER_ERROR, ProviderError

MODES = ("ok", "fail", "slow", "break", "stall", "garble", "flaky")
FLAKY_EVERY = 3
GARBLED = "<<garbled output>> \u2603 {not json"
BREAK_AFTER = 2  # chunks delivered before a mid-stream break or stall


class ChaosSwitch:
    def __init__(self, store):
        self.store = store

    async def get_mode(self, name: str) -> str:
        return await self.store.get_json(f"chaos:{name}") or "ok"

    async def get_modes(self, names) -> dict[str, str]:
        """All modes in one store read (used by /status)."""
        names = list(names)
        vals = await self.store.get_many_json([f"chaos:{n}" for n in names])
        return {n: v or "ok" for n, v in zip(names, vals, strict=True)}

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
        self.calls = 0  # used by "flaky": every FLAKY_EVERY-th call fails

    def _flaky_hit(self, mode: str) -> bool:
        self.calls += 1
        return mode == "flaky" and self.calls % FLAKY_EVERY == 0

    async def chat(self, body: dict) -> dict:
        mode = await self.switch.get_mode(self.name)
        if mode == "fail" or self._flaky_hit(mode):
            raise ProviderError(self.name, SERVER_ERROR, 503, detail="chaos: simulated failure")
        if mode == "slow":
            await asyncio.sleep(self.slow_s)
        reply = await self.inner.chat(body)
        if mode == "garble":
            reply = {**reply, "choices": [{**reply["choices"][0], "message": {
                "role": "assistant", "content": GARBLED}}]}
        return reply

    async def stream(self, body: dict):
        mode = await self.switch.get_mode(self.name)
        if mode == "fail" or self._flaky_hit(mode):
            raise ProviderError(self.name, SERVER_ERROR, 503, detail="chaos: simulated failure")
        if mode == "slow":
            await asyncio.sleep(self.slow_s)
        if mode == "garble":
            yield GARBLED
            return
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
