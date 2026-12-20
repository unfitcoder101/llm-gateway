"""Real providers that speak the OpenAI chat-completions format.

Groq and Gemini both expose an OpenAI-compatible endpoint, so one small class
covers both. The API key is passed in from Settings (env vars) and only ever
put in the Authorization header — never logged.
"""
import json

import httpx

from core.errors import SERVER_ERROR, TIMEOUT, ProviderError, classify_status, parse_retry_after

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"


class OpenAICompatProvider:
    is_real = True

    def __init__(self, name: str, url: str, api_key: str, model: str,
                 connect_timeout_s: float, read_timeout_s: float, transport=None):
        self.name = name
        self.url = url
        self.model = model
        self._api_key = api_key
        self._timeout = httpx.Timeout(read_timeout_s, connect=connect_timeout_s)
        self._client = httpx.AsyncClient(timeout=self._timeout, transport=transport)

    async def chat(self, body: dict) -> dict:
        # Always use our configured model; the caller's "model" is ignored so a
        # public user cannot pick an expensive one.
        payload = {**body, "model": self.model}
        try:
            resp = await self._client.post(
                self.url, json=payload, headers={"Authorization": f"Bearer {self._api_key}"}
            )
        except httpx.TimeoutException:
            raise ProviderError(self.name, TIMEOUT) from None
        except httpx.TransportError as e:  # DNS failure, connection refused, ...
            raise ProviderError(self.name, SERVER_ERROR, detail=type(e).__name__) from e

        if resp.status_code >= 400:
            raise ProviderError(
                self.name, classify_status(resp.status_code), resp.status_code,
                retry_after=parse_retry_after(resp.headers.get("retry-after")),
            )
        return resp.json()


    async def stream(self, body: dict):
        """Yield content deltas from the provider's SSE stream. Leaving this generator early
        (cancel/aclose) closes the HTTP response, which tells the provider to stop."""
        payload = {**body, "model": self.model, "stream": True}
        try:
            async with self._client.stream("POST", self.url, json=payload, headers={
                    "Authorization": f"Bearer {self._api_key}"}) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    raise ProviderError(
                        self.name, classify_status(resp.status_code), resp.status_code,
                        retry_after=parse_retry_after(resp.headers.get("retry-after")))
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    try:
                        delta = json.loads(data)["choices"][0]["delta"].get("content")
                    except (ValueError, KeyError, IndexError):
                        continue  # keep-alives / non-content events
                    if delta:
                        yield delta
        except httpx.TimeoutException:
            raise ProviderError(self.name, TIMEOUT) from None
        except httpx.TransportError as e:
            raise ProviderError(self.name, SERVER_ERROR, detail=type(e).__name__) from e


def build_real_providers(s) -> dict:
    """Create only the real providers whose key is set."""
    out = {}
    if s.groq_api_key:
        out["groq"] = OpenAICompatProvider("groq", GROQ_URL, s.groq_api_key, s.groq_model,
                                           s.connect_timeout_s, s.read_timeout_s)
    if s.gemini_api_key:
        out["gemini"] = OpenAICompatProvider("gemini", GEMINI_URL, s.gemini_api_key,
                                             s.gemini_model, s.connect_timeout_s,
                                             s.read_timeout_s)
    return out
