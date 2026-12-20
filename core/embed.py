"""Embedders: turn text into a vector so "similar meaning" can be measured as cosine similarity.

Three implementations behind one tiny interface (`async embed(text) -> list[float]`, unit length):
  TrigramHashEmbedder  - always available, no model, no network: hash character trigrams into a
                         fixed-size vector. Captures spelling/word overlap, NOT meaning.
  ApiEmbedder          - an OpenAI-compatible /embeddings endpoint. Model id comes from the
                         EMBED_MODEL env var; key from the environment. Never called in tests/CI.
  LocalSTEmbedder      - optional sentence-transformers model on CPU via PyTorch. Lives in
                         requirements-ml.txt, so it is NOT in the gateway image.
Which one is good enough is decided by the paraphrase/near-miss evaluation (docs/results/semantic-*).
"""
import asyncio
import math
import re
import zlib
from typing import Protocol


class Embedder(Protocol):
    name: str

    async def embed(self, text: str) -> list[float]: ...


def _normalize(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    return v if n == 0 else [x / n for x in v]


def cosine(a: list[float], b: list[float]) -> float:
    """Both vectors are unit length, so the dot product is the cosine."""
    return sum(x * y for x, y in zip(a, b, strict=True))


class TrigramHashEmbedder:
    name = "trigram-hash"

    def __init__(self, dim: int = 512):
        self.dim = dim

    def vector(self, text: str) -> list[float]:
        t = " " + re.sub(r"\s+", " ", text.lower().strip()) + " "
        v = [0.0] * self.dim
        for i in range(len(t) - 2):
            gram = t[i:i + 3]
            h = zlib.crc32(gram.encode())          # crc32, not hash(): stable across processes
            v[h % self.dim] += -1.0 if (h >> 16) & 1 else 1.0   # signed hashing reduces collisions' bias
        return _normalize(v)

    async def embed(self, text: str) -> list[float]:
        return self.vector(text)


class ApiEmbedder:
    """OpenAI-compatible embeddings endpoint (POST {base}/embeddings). Not used by default."""

    def __init__(self, base_url: str, api_key: str, model: str, client=None):
        import httpx
        self.name = f"api:{model}"
        self.url = base_url.rstrip("/") + "/embeddings"
        self.model, self._key = model, api_key
        self._client = client or httpx.AsyncClient(timeout=10)

    async def embed(self, text: str) -> list[float]:
        r = await self._client.post(self.url, json={"model": self.model, "input": text},
                                    headers={"Authorization": f"Bearer {self._key}"})
        r.raise_for_status()
        return _normalize([float(x) for x in r.json()["data"][0]["embedding"]])


class LocalSTEmbedder:
    """sentence-transformers on CPU. Imports lazily so the gateway never needs torch."""

    def __init__(self, model_name: str = "sentence-transformers/all-MiniLM-L6-v2"):
        from sentence_transformers import SentenceTransformer
        self.name = f"local:{model_name.split('/')[-1]}"
        self._model = SentenceTransformer(model_name, device="cpu")

    async def embed(self, text: str) -> list[float]:
        vec = await asyncio.to_thread(self._model.encode, text, normalize_embeddings=True)
        return [float(x) for x in vec]
