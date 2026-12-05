"""train_stream.py [--arch s64] [--epochs 30] [--qat 12] [--out runs/name]

Trains the network for the way the chip uses it.  The examples are two-second
windows with a word somewhere in them (data/cache/stream_*.npz).  The loss is
on the chip's own running score, s = s - (s >> 2) + column score, at every
output column: the word's class in the half second after the word, silence
well before and well after it, and nothing asked in between.

The report is the chip's decision rule run on the test windows with integer
arithmetic: a word is accepted when its score beats silence and unknown by
the threshold, once per utterance."""
import argparse, json, os, time
import numpy as np
import torch
import torch.nn.functional as F

from tv import data, model

p = argparse.ArgumentParser()
p.add_argument("--arch", default="s64")
p.add_argument("--epochs", type=int, default=30)
p.add_argument("--qat", type=int, default=12)
p.add_argument("--lr", type=float, default=3e-3)
p.add_argument("--batch", type=int, default=256)
p.add_argument("--out", default=None)
args = p.parse_args()
out = args.out or os.path.join("runs", args.arch + "-stream")
os.makedirs(out, exist_ok=True)
torch.manual_seed(1)
dev = torch.device("mps" if torch.backends.mps.is_available() else "cpu")
SPEC = model.ARCHS[args.arch]
FIRST, STEP = model.column_frames(SPEC)
WORD_FROM, WORD_TO = 36, 58          # frames after the clip starts in which the word must be the answer
QUIET_BEFORE, QUIET_AFTER = 12, 82   # before / after these, silence must be the answer


def load(name):
    d = np.load(os.path.join(data.CACHE, "stream_%s.npz" % name))
    return d["x"], d["y"].astype(np.int64), d["start"].astype(np.int64)


def column_labels(y, start, ncol):
    """(windows, columns): the class wanted at each column, -1 where nothing is asked"""
    e = FIRST + STEP * np.arange(ncol)[None, :] - start[:, None]      # frames since the clip started
    lab = np.full(e.shape, -1, dtype=np.int64)
    lab[(e < QUIET_BEFORE) | (e >= QUIET_AFTER)] = 0
    word = (e >= WORD_FROM) & (e <= WORD_TO)
    lab[word] = np.broadcast_to(y[:, None], e.shape)[word]
    lab[y == 0] = 0
    return lab


xtr, ytr, str_ = load("train")
NCOL = (xtr.shape[1] - 1 - FIRST) // STEP + 1
ltr = column_labels(ytr, str_, NCOL)
sets = {n: load(n) for n in ("dev_noisy", "dev_clean", "test_noisy", "test_clean")}
ncls = len(data.CLASSES)
freq = np.bincount(ltr[ltr >= 0], minlength=ncls).astype(np.float64)
cw_t = torch.tensor((freq.mean() / freq) ** 0.5, dtype=torch.float32, device=dev)
net = model.FloatNet(args.arch).to(dev)
quant = False
print("%s: %d weights, %d windows, %d columns each (one per %d ms), labelled columns per class %s" % (
    args.arch, model.Net(args.arch).n_weights(), len(xtr), NCOL, STEP * 20, freq.astype(int).tolist()))
X = torch.tensor(xtr, device=dev)                 # uint8: converted per batch
L = torch.tensor(ltr, device=dev)


def loss_of(xb, lb):
    s = model.leaky(net.columns(xb), quant)       # (batch, 9, columns)
    return F.cross_entropy(s, lb, weight=cw_t, ignore_index=-1, label_smoothing=0.05)


def dev_score():
    x, y, st = sets["dev_noisy"]
    lab = torch.tensor(column_labels(y, st, NCOL))
    net.eval()
    with torch.no_grad():
        pred = torch.cat([model.leaky(net.columns(torch.tensor(x[i:i + 2048], dtype=torch.float32, device=dev)), quant).argmax(1).cpu() for i in range(0, len(x), 2048)])
    m = lab >= 0
    return float((pred[m] == lab[m]).float().mean())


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
            xb = X[idx].float()
            xb = (xb + torch.randint(-6, 7, (len(idx), 1, 1), device=dev)).clamp(0, 255) * (xb > 0)
            loss = loss_of(xb, L[idx])
            opt.zero_grad(); loss.backward(); opt.step(); sched.step()
            tot += loss.item(); n += 1
        acc = dev_score()
        if acc > best:
            best, best_state = acc, {k: v.detach().clone() for k, v in net.state_dict().items()}
        if ep % 5 == 4 or ep == epochs - 1:
            print("%s epoch %2d  loss %.3f  labelled dev columns right %.4f  (%.0f s)" % (tag, ep + 1, tot / n, acc, time.time() - t0), flush=True)
    net.load_state_dict(best_state)


def decide(scores, thr):
    """The chip's rule on integer running scores (windows, columns, 9).
    Returns the first accepted class per window (0 = none)."""
    n = len(scores)
    armed = np.ones(n, dtype=bool)
    first = np.zeros(n, dtype=np.int64)
    for t in range(scores.shape[1]):
        s = scores[:, t, :]
        bg = s[:, :2].max(1)
        kw = s[:, 2:].argmax(1) + 2
        margin = s[np.arange(n), kw] - bg
        hit = (margin > thr) & armed
        first = np.where(hit & (first == 0), kw, first)
        armed = np.where(margin > thr, False, np.where(margin <= 0, True, armed))
    return first


def stream_scores(layers, x):
    cols = np.concatenate([model.infer_int(layers, x[i:i + 4096], columns=True) for i in range(0, len(x), 4096)])   # (n, 9, columns)
    s = np.zeros(cols.shape[:2], dtype=np.int64)
    out = []
    for t in range(cols.shape[2]):
        s = s - (s >> 2) + cols[:, :, t]
        out.append(s)
    return np.stack(out, axis=1)


def rates(first, y, start):
    whole = (start >= 0) & (start + WORD_TO <= 99)       # the word and the half second after it are inside the window
    kw = (y >= 2) & whole
    return dict(heard=float((first[kw] == y[kw]).mean()), wrong=float(((first[kw] != y[kw]) & (first[kw] != 0)).mean()),
                unknown=float((first[y == 1] != 0).mean()), silence=float((first[y == 0] != 0).mean()))


run(args.epochs, args.lr, "float")
net.eval()
net = net.fold_into(model.Net(args.arch).to(dev))
net.quant = quant = True
run(args.qat, args.lr / 10, "int  ")

layers = net.export()
sc = {n: stream_scores(layers, sets[n][0]) for n in sets}
print("largest score magnitude: %d (24 bits hold %d)" % (max(int(np.abs(v).max()) for v in sc.values()), 2 ** 23 - 1))
print("\nthreshold   dev noisy: heard / wrong word / unknown accepted / silence accepted")
table = {}
for thr in (0, 1024, 2048, 3072, 4096, 6144, 8192, 12288, 16384, 24576, 32768, 49152, 65536, 98304, 131072, 196608, 262144):
    r = rates(decide(sc["dev_noisy"], thr), sets["dev_noisy"][1], sets["dev_noisy"][2])
    table[thr] = r
    print("%8d    %.3f / %.3f / %.3f / %.4f" % (thr, r["heard"], r["wrong"], r["unknown"], r["silence"]))
# the largest threshold that still hears as much as possible while accepting at most 5% of unknown words
ok = [t for t in table if table[t]["unknown"] <= 0.05]
thr = min(ok) if ok else max(table)
print("\nthreshold %d:" % thr)
report = {"arch": args.arch, "threshold": thr}
for n in sets:
    first = decide(sc[n], thr)
    r = rates(first, sets[n][1], sets[n][2])
    report[n] = r
    y, st = sets[n][1], sets[n][2]
    whole = (st >= 0) & (st + WORD_TO <= 99)
    per = " ".join("%s %.2f" % (data.CLASSES[c], (first[(y == c) & whole] == c).mean()) for c in range(2, ncls))
    print("  %-10s heard %.3f, wrong word %.3f, unknown accepted %.3f, silence accepted %.4f | %s" % (n, r["heard"], r["wrong"], r["unknown"], r["silence"], per))
np.savez(os.path.join(out, "weights.npz"), **{"w%d" % i: l[0] for i, l in enumerate(layers)}, **{"b%d" % i: l[1] for i, l in enumerate(layers)},
         stride=[l[2] for l in layers], dilation=[l[3] for l in layers], threshold=thr)
json.dump(report, open(os.path.join(out, "report.json"), "w"), indent=1)
