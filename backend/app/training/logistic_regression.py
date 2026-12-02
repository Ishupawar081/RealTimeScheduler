"""Template: logistic regression with mini-batch SGD on a synthetic linearly separable dataset (numpy)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from _common import Reporter, args, device


def main():
    p, out = args()
    epochs, lr, n = int(p.get("epochs", 100)), float(p.get("lr", 0.1)), int(p.get("samples", 5000))
    features, batch, seed = int(p.get("features", 20)), int(p.get("batch", 128)), int(p.get("seed", 0))
    rng = np.random.default_rng(seed)
    w_true = rng.standard_normal(features)
    X = rng.standard_normal((n, features)); y = (X @ w_true + 0.3 * rng.standard_normal(n) > 0).astype(float)
    print(f"device: {device()[1]}; samples={n} features={features} epochs={epochs}", flush=True)
    w, b = np.zeros(features), 0.0
    rep = Reporter(out, epochs)
    for e in range(epochs):
        idx = rng.permutation(n)
        for i in range(0, n, batch):
            j = idx[i:i + batch]; z = X[j] @ w + b; pr = 1 / (1 + np.exp(-z)); g = pr - y[j]
            w -= lr * X[j].T @ g / len(j); b -= lr * g.mean()
        pr = 1 / (1 + np.exp(-(X @ w + b)))
        loss = float(-(y * np.log(pr + 1e-12) + (1 - y) * np.log(1 - pr + 1e-12)).mean())
        rep.step(e, loss=loss, accuracy=float(((pr > .5) == y).mean()))
    np.savez(os.path.join(out, "model.npz"), w=w, b=b)
    rep.done(final_loss=loss, final_accuracy=float(((pr > .5) == y).mean()), device=device()[1])


if __name__ == "__main__":
    main()
