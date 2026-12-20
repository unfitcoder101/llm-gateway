"""Idempotency keys: a retried POST must not run (or charge) twice.

Client sends `Idempotency-Key: <opaque string>`. Scope = tenant + key. Rules:
  first time          -> claim the key atomically (set_nx), do the work, store the response
  same key, same body -> replay the stored response, header `idempotent-replay: true`
  same key, other body-> 422 idempotency_key_reuse (the client has a bug; never guess)
  same key in flight  -> wait for the first request to finish, then replay (or 409 on timeout)
  first attempt failed-> key is deleted so a retry may run again (only 200s are stored)
Stored in the shared store, so replicas agree while Redis is up. While Redis is down each replica
only knows its own keys: a retry that lands on another replica runs again (documented).
Streaming requests are not idempotent-replayable and are rejected when a key is sent.
"""
import asyncio
import hashlib
import json
from dataclasses import dataclass

TTL_S = 24 * 3600
WAIT_S = 10.0
POLL_S = 0.02


def body_hash(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:24]


@dataclass
class Claim:
    kind: str               # "owner" | "replay" | "conflict" | "in_progress"
    key: str = ""
    response: dict | None = None


class Idempotency:
    def __init__(self, store, wait_s: float = WAIT_S, poll_s: float = POLL_S):
        self.store, self.wait_s, self.poll_s = store, wait_s, poll_s

    @staticmethod
    def _key(tenant: str, key: str) -> str:
        return f"idem:{tenant}:{key}"

    async def claim(self, tenant: str, key: str, body: dict) -> Claim:
        k, h = self._key(tenant, key), body_hash(body)
        if await self.store.set_nx(k, {"state": "pending", "hash": h}, TTL_S):
            return Claim("owner", k)
        waited = 0.0
        while True:
            rec = await self.store.get_json(k)
            if rec is None:                      # owner failed and released it: try to take over
                if await self.store.set_nx(k, {"state": "pending", "hash": h}, TTL_S):
                    return Claim("owner", k)
                continue
            if rec["hash"] != h:
                return Claim("conflict", k)
            if rec["state"] == "done":
                return Claim("replay", k, rec["response"])
            if waited >= self.wait_s:
                return Claim("in_progress", k)
            await asyncio.sleep(self.poll_s)
            waited += self.poll_s

    async def finish(self, claim: Claim, body: dict, response: dict):
        await self.store.set_json(claim.key, {"state": "done", "hash": body_hash(body),
                                              "response": response}, TTL_S)

    async def abandon(self, claim: Claim):
        await self.store.delete(claim.key)
