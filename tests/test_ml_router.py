"""The offline-trained router: gateway-side inference is plain Python and matches PyTorch when available."""
import json
from pathlib import Path

import pytest

from core.ml_router import MLRouter
from core.router import Router
from ml.features import FEATURE_NAMES, featurize
from tests.conftest import FakeProvider

WEIGHTS = Path("ml/weights/router.json")
MSGS = [{"role": "user", "content": "Extract the vendor and amount as JSON from: Invoice from Acme for $120.5?"}]


def test_features_have_the_documented_shape():
    f = featurize(MSGS)
    assert len(f) == len(FEATURE_NAMES) and f[FEATURE_NAMES.index("mentions_json")] == 1.0


def test_tiny_handmade_network_computes_what_we_expect():
    w = {"mean": [0.0] * 10, "std": [1.0] * 10, "w1": [[0.0] * 10], "b1": [0.0], "w2": [0.0], "b2": 0.0}
    assert MLRouter(w).p_cheap_ok(MSGS) == pytest.approx(0.5)          # sigmoid(0)
    w["b2"] = 40.0                                                      # saturates; no overflow
    assert MLRouter(w).p_cheap_ok(MSGS) == pytest.approx(1.0)


@pytest.mark.skipif(not WEIGHTS.exists(), reason="run ml/train_router.py first")
def test_saved_weights_load_and_router_uses_them():
    r = MLRouter.load(str(WEIGHTS))
    p = r.p_cheap_ok(MSGS)
    assert 0.0 <= p <= 1.0 and r.meta["label"].startswith("trained on SYNTHETIC")
    cheap, strong = FakeProvider("mock-cheap"), FakeProvider("mock-b")
    plan = Router("ml", ml=r, ml_threshold=0.5).plan([strong, cheap], {"messages": MSGS})
    assert plan.reason.startswith("ml: P(cheap ok)=")


@pytest.mark.skipif(not WEIGHTS.exists(), reason="run ml/train_router.py first")
def test_pure_python_matches_pytorch_when_torch_is_installed():
    torch = pytest.importorskip("torch")
    w = json.loads(WEIGHTS.read_text())
    net = torch.nn.Sequential(torch.nn.Linear(10, len(w["b1"])), torch.nn.ReLU(), torch.nn.Linear(len(w["b1"]), 1))
    with torch.no_grad():
        net[0].weight.copy_(torch.tensor(w["w1"]))
        net[0].bias.copy_(torch.tensor(w["b1"]))
        net[2].weight.copy_(torch.tensor([w["w2"]]))
        net[2].bias.copy_(torch.tensor([w["b2"]]))
        x = (torch.tensor([featurize(MSGS)]) - torch.tensor(w["mean"])) / torch.tensor(w["std"])
        want = torch.sigmoid(net(x)).item()
    assert MLRouter(w).p_cheap_ok(MSGS) == pytest.approx(want, abs=1e-5)
