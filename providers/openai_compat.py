"""Real providers that speak the OpenAI chat-completions format.

Groq and Gemini both expose an OpenAI-compatible endpoint, so one small class
covers both. The API key is passed in from Settings (env vars) and only ever
put in the Authorization header — never logged.
"""
import httpx

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"


class OpenAICompatProvider:
    is_real = True

    def __init__(self, name: str, url: str, api_key: str, model: str,
                 connect_timeout_s: float, read_timeout_s: float):
        self.name = name
        self.url = url
        self.model = model
        self._api_key = api_key
        self._timeout = httpx.Timeout(read_timeout_s, connect=connect_timeout_s)
        self._client = httpx.AsyncClient(timeout=self._timeout)

    async def chat(self, body: dict) -> dict:
        # Always use our configured model; the caller's "model" is ignored so a
        # public user cannot pick an expensive one.
        payload = {**body, "model": self.model}
        resp = await self._client.post(
            self.url, json=payload, headers={"Authorization": f"Bearer {self._api_key}"}
        )
        resp.raise_for_status()
        return resp.json()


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
