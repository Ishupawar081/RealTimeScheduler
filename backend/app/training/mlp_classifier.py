"""Template: 2-layer MLP classifier on a synthetic 3-class spiral dataset (real gradient descent).
Uses PyTorch on the assigned CUDA device when available, otherwise numpy on CPU."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from _common import Reporter, args, device


def spiral(n, classes, rng):
    X = np.zeros((n * classes, 2)); y = np.zeros(n * classes, dtype=int)
    for c in range(classes):
        r = np.linspace(0.0, 1, n); t = np.linspace(c * 4, (c + 1) * 4, n) + rng.normal(0, 0.2, n)
        X[c * n:(c + 1) * n] = np.c_[r * np.sin(t), r * np.cos(t)]; y[c * n:(c + 1) * n] = c
    return X, y


def main():
    p, out = args()
    epochs, hidden, lr = int(p.get("epochs", 200)), int(p.get("hidden", 64)), float(p.get("lr", 0.5))
    n, seed = int(p.get("samples", 3000)) // 3, int(p.get("seed", 0))
    rng = np.random.default_rng(seed)
    X, y = spiral(n, 3, rng)
    kind, name = device()
    print(f"device: {name}; samples={len(X)} hidden={hidden} epochs={epochs} lr={lr}", flush=True)
    rep = Reporter(out, epochs)
    if kind == "cuda":
        import torch
        dev = torch.device("cuda")
        Xt, yt = torch.tensor(X, dtype=torch.float32, device=dev), torch.tensor(y, device=dev)
        model = torch.nn.Sequential(torch.nn.Linear(2, hidden), torch.nn.ReLU(), torch.nn.Linear(hidden, 3)).to(dev)
        opt = torch.optim.SGD(model.parameters(), lr=lr)
        for e in range(epochs):
            opt.zero_grad(); logits = model(Xt); loss = torch.nn.functional.cross_entropy(logits, yt)
            loss.backward(); opt.step()
            acc = (logits.argmax(1) == yt).float().mean().item()
            rep.step(e, loss=float(loss.item()), accuracy=acc)
        torch.save(model.state_dict(), os.path.join(out, "model.pt"))
        rep.done(final_loss=float(loss.item()), final_accuracy=acc, device=name)
        return
    W1 = 0.01 * rng.standard_normal((2, hidden)); b1 = np.zeros(hidden)
    W2 = 0.01 * rng.standard_normal((hidden, 3)); b2 = np.zeros(3)
    for e in range(epochs):
        h = np.maximum(0, X @ W1 + b1); s = h @ W2 + b2
        s -= s.max(1, keepdims=True); pr = np.exp(s); pr /= pr.sum(1, keepdims=True)
        loss = -np.log(pr[np.arange(len(y)), y] + 1e-12).mean() + 1e-3 * 0.5 * ((W1 ** 2).sum() + (W2 ** 2).sum())
        acc = float((pr.argmax(1) == y).mean())
        d = pr; d[np.arange(len(y)), y] -= 1; d /= len(y)
        dW2 = h.T @ d + 1e-3 * W2; db2 = d.sum(0)
        dh = d @ W2.T; dh[h <= 0] = 0
        dW1 = X.T @ dh + 1e-3 * W1; db1 = dh.sum(0)
        W1 -= lr * dW1; b1 -= lr * db1; W2 -= lr * dW2; b2 -= lr * db2
        rep.step(e, loss=float(loss), accuracy=acc)
    np.savez(os.path.join(out, "model.npz"), W1=W1, b1=b1, W2=W2, b2=b2)
    rep.done(final_loss=float(loss), final_accuracy=acc, device=name)


if __name__ == "__main__":
    main()
