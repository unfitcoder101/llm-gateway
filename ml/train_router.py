"""Train the tiny router classifier OFFLINE with PyTorch. Never imported by the gateway.

    .venv-ml/bin/python -m ml.train_router            # reads ml/data/router_train.jsonl, writes ml/weights/router.json

Model: 10 prompt features (ml/features.py) -> Linear(10,8) -> ReLU -> Linear(8,1) -> sigmoid =
P(the cheap tier answers this prompt correctly). Trained with binary cross-entropy, Adam, a fixed
seed and full-batch steps (the dataset has ~120 rows). The weights go to plain JSON; the gateway
runs the same forward pass in pure Python (core/ml_router.py), and a test checks that PyTorch and
the pure-Python version agree.
The training labels come from SYNTHETIC cassettes (evals/route_eval.py): this shows how the
pipeline works end to end, not that the router would beat a heuristic on real traffic.
"""
import argparse
import json
import random
from pathlib import Path

from ml.features import FEATURE_NAMES, featurize


def load(path: str):
    rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    return [featurize(r["messages"]) for r in rows], [1.0 if r["cheap_ok"] else 0.0 for r in rows]


def main():
    import torch
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", default="ml/data/router_train.jsonl")
    ap.add_argument("--out", default="ml/weights/router.json")
    ap.add_argument("--epochs", type=int, default=400)
    ap.add_argument("--hidden", type=int, default=8)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    random.seed(a.seed)
    torch.manual_seed(a.seed)
    X, y = load(a.train)
    Xt, yt = torch.tensor(X), torch.tensor(y).unsqueeze(1)
    mean, std = Xt.mean(0), Xt.std(0).clamp_min(1e-6)
    Xn = (Xt - mean) / std
    net = torch.nn.Sequential(torch.nn.Linear(len(FEATURE_NAMES), a.hidden), torch.nn.ReLU(),
                              torch.nn.Linear(a.hidden, 1))
    opt = torch.optim.Adam(net.parameters(), lr=0.02, weight_decay=1e-3)
    loss_fn = torch.nn.BCEWithLogitsLoss()
    for _ in range(a.epochs):
        opt.zero_grad()
        loss = loss_fn(net(Xn), yt)
        loss.backward()
        opt.step()
    with torch.no_grad():
        p = torch.sigmoid(net(Xn))
        acc = ((p > 0.5).float() == yt).float().mean().item()
    out = {"mean": mean.tolist(), "std": std.tolist(),
           "w1": net[0].weight.detach().tolist(), "b1": net[0].bias.detach().tolist(),
           "w2": net[2].weight[0].detach().tolist(), "b2": float(net[2].bias.detach()[0]),
           "meta": {"features": FEATURE_NAMES, "train_rows": len(X), "epochs": a.epochs, "seed": a.seed,
                    "final_train_loss": round(loss.item(), 4), "train_accuracy": round(acc, 4),
                    "torch": torch.__version__, "label": "trained on SYNTHETIC cassette labels"}}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=1))
    print(f"wrote {a.out}: train loss {loss.item():.4f}, train accuracy {acc:.3f} on {len(X)} rows")


if __name__ == "__main__":
    main()
