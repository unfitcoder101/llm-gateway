"""Gateway-side inference for the tiny router classifier trained by ml/train_router.py.

Weights are plain JSON (trained offline in PyTorch). Inference is a two-layer network written in
pure Python: Linear -> ReLU -> Linear -> sigmoid on ~10 inputs. No torch or numpy in the gateway.
(The brief suggested numpy-only inference; plain Python is used instead because the net is tiny and
it keeps the image dependency-free. Swapping in numpy would be a 5-line change.)
"""
import json
import math

from ml.features import featurize


class MLRouter:
    def __init__(self, w: dict):
        self.mean, self.std = w["mean"], w["std"]
        self.w1, self.b1, self.w2, self.b2 = w["w1"], w["b1"], w["w2"], w["b2"]
        self.meta = w.get("meta", {})

    @classmethod
    def load(cls, path: str) -> "MLRouter":
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f))

    def p_cheap_ok(self, messages: list) -> float:
        """Estimated probability that the CHEAP tier answers this prompt correctly."""
        x = [(v - m) / (s or 1.0) for v, m, s in zip(featurize(messages), self.mean, self.std, strict=True)]
        hidden = [max(0.0, sum(w * v for w, v in zip(row, x, strict=True)) + b)
                  for row, b in zip(self.w1, self.b1, strict=True)]
        z = sum(w * h for w, h in zip(self.w2, hidden, strict=True)) + self.b2
        return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))
