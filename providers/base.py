"""What every provider looks like to the gateway.

A provider has a `name`, says whether it is a real paid API (`is_real`), and
has one async method `chat(body) -> dict` returning an OpenAI-style response.
On failure it raises a ProviderError (see core/errors.py).
"""
from typing import Protocol


class Provider(Protocol):
    name: str
    is_real: bool

    async def chat(self, body: dict) -> dict: ...

    def stream(self, body: dict):
        """Async generator of text deltas (optional; needed only for stream=true)."""
        ...
