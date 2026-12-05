"""train.py [--arch dilated] [--epochs 30] [--qat 15] [--out runs/name]

Trains the network on data/cache/feat_*.npz: first in floating point with
batch normalization, which is then folded into the convolutions, then with
the weights and activations rounded to their integer steps.  Saves the
integer weights and reports accuracy from the integer inference (numpy), not
from the training framework."""
import argparse, json, os, time
import numpy as np
import torch
import torch.nn.functional as F

from tv import data, model

p = argparse.ArgumentParser()
p.add_argument("--arch", default="dilated")
p.add_argument("--epochs", type=int, default=30)
p.add_argument("--qat", type=int, default=15)
p.add_argument("--lr", type=float, default=3e-3)
p.add_argument("--batch", type=int, default=256)
p.add_argument("--out", default=None)
p.add_argument("--seed", type=int, default=1)
args = p.parse_args()
out = args.out or os.path.join("runs", args.arch)
os.makedirs(out, exist_ok=True)
torch.manual_seed(args.seed)
dev = torch.device("mps" if torch.backends.mps.is_available() else "cpu")


def load(name):
    d = np.load(os.path.join(data.CACHE, "feat_%s.npz" % name))
    return d["x"], d["y"].astype(np.int64), d["source"]


xtr, ytr, _ = load("train")
sets = {n: load(n) for n in ("dev_noisy", "dev_clean", "test_noisy", "test_clean")}
ncls = len(data.CLASSES)
freq = np.bincount(ytr, minlength=ncls).astype(np.float64)
present = freq > 0
cw = np.where(present, (freq[present].mean() / np.maximum(freq, 1)) ** 0.5, 0.0)
cw_t = torch.tensor(cw, dtype=torch.float32, device=dev)
net = model.FloatNet(args.arch, n_out=ncls).to(dev)
print("%s: %d weights, %d training examples, class counts %s" % (args.arch, model.Net(args.arch, n_out=ncls).n_weights(), len(xtr), freq.astype(int).tolist()))
X = torch.tensor(xtr, dtype=torch.float32, device=dev)
Y = torch.tensor(ytr, device=dev)


def evaluate_torch(name):
    x, y, _ = sets[name]
    net.eval()
    with torch.no_grad():
        pred = torch.cat([net(torch.tensor(x[i:i + 4096], dtype=torch.float32, device=dev)).argmax(1).cpu() for i in range(0, len(x), 4096)]).numpy()
    return (pred == y).mean()


def run(epochs, lr, tag):
    global net
    opt = torch.optim.AdamW(net.parameters(), lr=lr, weight_decay=1e-4)
    steps = epochs * (len(X) // args.batch)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=steps, pct_start=0.1)
    best, best_state = -1.0, None
    for ep in range(epochs):
        net.train()
        perm = torch.randperm(len(X), device=dev)
        t0, tot, n = time.time(), 0.0, 0
        for i in range(0, len(perm) - args.batch + 1, args.batch):
            idx = perm[i:i + args.batch]
            xb = X[idx]
            # a random gain in the log domain (1/8 octave steps), the same for the whole clip
            xb = (xb + torch.randint(-6, 7, (len(idx), 1, 1), device=dev)).clamp(0, 255) * (xb > 0)
            loss = F.cross_entropy(net(xb), Y[idx], weight=cw_t, label_smoothing=0.05)
            opt.zero_grad(); loss.backward(); opt.step(); sched.step()
            tot += loss.item(); n += 1
        acc = evaluate_torch("dev_noisy")
        if acc > best:
            best, best_state = acc, {k: v.detach().clone() for k, v in net.state_dict().items()}
        if ep % 5 == 4 or ep == epochs - 1:
            print("%s epoch %2d  loss %.3f  dev noisy %.4f  clean %.4f  (%.0f s)" % (tag, ep + 1, tot / n, acc, evaluate_torch("dev_clean"), time.time() - t0), flush=True)
    net.load_state_dict(best_state)


run(args.epochs, args.lr, "float")
net.eval()
net = net.fold_into(model.Net(args.arch, n_out=ncls).to(dev))
print("folded: dev noisy %.4f; weights outside the 8-bit range: %s" % (evaluate_torch("dev_noisy"), [int((w.abs() > 127 / model.W_STEP).sum()) for w in net.w]))
net.quant = True
print("rounded, before retraining: dev noisy %.4f" % evaluate_torch("dev_noisy"))
run(args.qat, args.lr / 10, "int  ")

layers = net.export()
np.savez(os.path.join(out, "weights.npz"), **{"w%d" % i: l[0] for i, l in enumerate(layers)}, **{"b%d" % i: l[1] for i, l in enumerate(layers)},
         stride=[l[2] for l in layers], dilation=[l[3] for l in layers])
report = {"arch": args.arch, "weights": net.n_weights()}
for name, (x, y, src) in sets.items():
    s = model.infer_int(layers, x)
    pred = s.argmax(1)
    with torch.no_grad():
        st = torch.cat([net(torch.tensor(x[i:i + 4096], dtype=torch.float32, device=dev)).cpu() for i in range(0, len(x), 4096)]).numpy()
    same = np.array_equal(np.round(st * model.B_STEP).astype(np.int64), s)
    # with a threshold: a keyword is accepted when its score beats silence and unknown by a margin
    margin = s[:, 2:].max(1) - s[:, :2].max(1)
    kwp = s[:, 2:].argmax(1) + 2
    unk = np.sort(margin[y == 1])
    roc = {}
    for fa in (0.05, 0.02, 0.01):
        thr = unk[int(len(unk) * (1 - fa))]
        ok = (margin > thr) & (kwp == y)
        roc[fa] = (int(thr), float(ok[y > 1].mean()), float((margin[y == 0] > thr).mean()))
    cm = np.zeros((ncls, ncls), dtype=int)
    np.add.at(cm, (y, pred), 1)
    report[name] = {"accuracy": float((pred == y).mean()), "torch_equals_integer": bool(same), "confusion": cm.tolist(), "roc": roc}
    print("\n%s: accuracy %.4f (integer inference; equal to the trained graph: %s)" % (name, (pred == y).mean(), same))
    for fa, (thr, rec, sil) in roc.items():
        print("  unknown words accepted %.0f%% (margin > %d): keywords recognized %.3f, silence accepted %.4f" % (fa * 100, thr, rec, sil))
    print("%9s " % "" + " ".join("%7s" % c[:7] for c in data.CLASSES) + "   recall")
    for i, c in enumerate(data.CLASSES):
        if cm[i].sum():
            print("%9s " % c + " ".join("%7d" % v for v in cm[i]) + "   %.3f" % (cm[i, i] / cm[i].sum()))
json.dump(report, open(os.path.join(out, "report.json"), "w"), indent=1)
