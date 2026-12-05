"""train_stream.py [--arch s64] [--epochs 30] [--qat 12] [--out runs/name]

Trains the network for the way the chip uses it.  The examples are three-second
windows with one to three words one after the other (data/cache/stream_*.npz).
The loss is on the chip's own running score, s = s - (s >> 2) + column score,
at every output column: a word's class in the half second after that word,
silence well away from any word, and nothing asked in between.

The report is the chip's decision rule run on the test windows with integer
arithmetic: a word is accepted when its score beats silence and unknown by
the threshold, once per utterance (again only after the scores have fallen
back, or when a different word takes over)."""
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
    """y, start: (windows, words).  Returns (windows, columns): the class
    wanted at each column, -1 where nothing is asked."""
    frame = FIRST + STEP * np.arange(ncol)[None, :]
    lab = np.zeros((len(y), ncol), dtype=np.int64)
    for i in range(y.shape[1]):
        e = frame - start[:, i:i + 1]                         # frames since word i started
        there = start[:, i:i + 1] > -900
        lab[there & (e >= QUIET_BEFORE) & (e < QUIET_AFTER)] = -1
    for i in range(y.shape[1]):
        e = frame - start[:, i:i + 1]
        word = (start[:, i:i + 1] > -900) & (e >= WORD_FROM) & (e <= WORD_TO)
        lab[word] = np.broadcast_to(y[:, i:i + 1], e.shape)[word]
    return lab


xtr, ytr, str_ = load("train")
NCOL = (xtr.shape[1] - 1 - FIRST) // STEP + 1
ltr = column_labels(ytr, str_, NCOL)
sets = {n: load(n) for n in ("dev_noisy", "dev_clean", "test_noisy", "test_clean")}
ncls = len(data.CLASSES)
freq = np.bincount(ltr[ltr >= 0], minlength=ncls).astype(np.float64)
cw_t = torch.tensor((freq.mean() / freq) ** 0.5, dtype=torch.float32, device=dev)
net = model.FloatNet(args.arch, n_out=ncls).to(dev)
quant = False
print("%s: %d weights, %d windows, %d columns each (one per %d ms), labelled columns per class %s" % (
    args.arch, model.Net(args.arch, n_out=ncls).n_weights(), len(xtr), NCOL, STEP * 20, freq.astype(int).tolist()))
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
    Returns (windows, columns): the class accepted at each column, 0 = none."""
    n = len(scores)
    armed = np.ones(n, dtype=bool)
    lastk = np.zeros(n, dtype=np.int64)
    ev = np.zeros(scores.shape[:2], dtype=np.int64)
    for t in range(scores.shape[1]):
        s = scores[:, t, :]
        bg = s[:, :2].max(1)
        kw = s[:, 2:].argmax(1) + 2
        margin = s[np.arange(n), kw] - bg
        ev[:, t] = np.where((margin > thr) & (armed | (kw != lastk)), kw, 0)
        lastk = np.where(ev[:, t] != 0, kw, lastk)
        armed = np.where(margin > thr, False, np.where(margin <= 0, True, armed))
    return ev


def stream_scores(layers, x):
    cols = np.concatenate([model.infer_int(layers, x[i:i + 4096], columns=True) for i in range(0, len(x), 4096)])   # (n, 9, columns)
    s = np.zeros(cols.shape[:2], dtype=np.int64)
    out = []
    for t in range(cols.shape[2]):
        s = s - (s >> 2) + cols[:, :, t]
        out.append(s)
    return np.stack(out, axis=1)


HEAR_FROM, HEAR_TO = WORD_FROM - 12, WORD_TO + 16     # frames after a word starts in which accepting it counts


def rates(ev, y, start):
    """heard: keywords accepted as themselves in their time; wrong: keyword
    accepts that no word in the window explains, per keyword spoken; unknown:
    unknown words during which something was accepted; silence: windows
    without any word in which something was accepted.  Also heard per class."""
    ncol = ev.shape[1]
    frame = FIRST + STEP * np.arange(ncol)[None, :]
    explained = np.zeros(ev.shape, dtype=bool)
    heard = np.zeros(y.shape, dtype=bool)
    during = []
    for i in range(y.shape[1]):
        e = frame - start[:, i:i + 1]
        inside = (start[:, i:i + 1] > -900) & (e >= HEAR_FROM) & (e <= HEAR_TO)
        match = inside & (ev == y[:, i:i + 1]) & (y[:, i:i + 1] >= 2)
        explained |= match
        heard[:, i] = match.any(1)
        during.append(inside)
    whole = (start >= 0) & (start + HEAR_TO <= xtr.shape[1] - 1)
    kw = (y >= 2) & whole
    stray = (ev != 0) & ~explained
    unk = np.stack([(stray & during[i]).any(1) for i in range(y.shape[1])], axis=1)
    isunk = (y == 1) & whole
    empty = (start <= -900).all(1)
    out = dict(heard=float(heard[kw].mean()), wrong=float(stray[~empty].sum() / max(1, kw.sum())),
               unknown=float(unk[isunk].mean()), silence=float(stray[empty].any(1).mean()))
    out["per"] = [float(heard[kw & (y == c)].mean()) for c in range(2, ncls)]
    return out


run(args.epochs, args.lr, "float")
net.eval()
net = net.fold_into(model.Net(args.arch, n_out=ncls).to(dev))
net.quant = quant = True
run(args.qat, args.lr / 10, "int  ")

layers = net.export()
sc = {n: stream_scores(layers, sets[n][0]) for n in sets}
print("largest score magnitude: %d (24 bits hold %d)" % (max(int(np.abs(v).max()) for v in sc.values()), 2 ** 23 - 1))
print("\nthreshold   dev noisy: heard / stray accepts per keyword / unknown accepted / silence accepted")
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
    r = rates(decide(sc[n], thr), sets[n][1], sets[n][2])
    report[n] = r
    per = " ".join("%s %.2f" % (data.CLASSES[c], v) for c, v in zip(range(2, ncls), r["per"]))
    print("  %-10s heard %.3f, stray accepts per keyword %.3f, unknown accepted %.3f, silence accepted %.4f | %s" % (n, r["heard"], r["wrong"], r["unknown"], r["silence"], per))
np.savez(os.path.join(out, "weights.npz"), **{"w%d" % i: l[0] for i, l in enumerate(layers)}, **{"b%d" % i: l[1] for i, l in enumerate(layers)},
         stride=[l[2] for l in layers], dilation=[l[3] for l in layers], threshold=thr)
json.dump(report, open(os.path.join(out, "report.json"), "w"), indent=1)
