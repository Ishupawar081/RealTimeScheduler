"""Shared helpers for training programs. Progress/metrics are exchanged with the runner through files in the job
directory, so the program never needs database access (isolation) and the runner can survive program crashes."""
import argparse, json, os, time


def args():
    p = argparse.ArgumentParser()
    p.add_argument("--params", required=True)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    with open(a.params) as f:
        return json.load(f), a.out


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)                      # atomic: the runner never reads a half-written file


def device():
    """('cuda', name) only when PyTorch sees the GPU(s) the runner assigned via CUDA_VISIBLE_DEVICES."""
    if os.environ.get("RTS_DEVICE_KIND") == "cuda":
        try:
            import torch
            if torch.cuda.is_available():
                return "cuda", torch.cuda.get_device_name(0)
        except Exception:
            pass
    return "cpu", "cpu (numpy)"


class Reporter:
    def __init__(self, out, total):
        self.out, self.total, self.t0 = out, total, time.time()

    def step(self, i, **m):
        write_json(os.path.join(self.out, "progress.json"),
                   {"progress": round((i + 1) / self.total, 4), "step": i + 1, "total": self.total,
                    "elapsed_s": round(time.time() - self.t0, 2), **m})
        print(f"[{i + 1}/{self.total}] " + " ".join(f"{k}={v:.4f}" if isinstance(v, float) else f"{k}={v}"
                                                   for k, v in m.items()), flush=True)

    def done(self, **m):
        write_json(os.path.join(self.out, "metrics.json"), {"elapsed_s": round(time.time() - self.t0, 2), **m})
