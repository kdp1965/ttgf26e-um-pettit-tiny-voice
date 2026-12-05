"""tune_thresholds.py WEIGHTS.npz [--gap=1.2] [--n=60] [--budget=12] [--fast]
A threshold per word for any network and word set (TV_SET chooses the set).
Sequences of every word of the set with three other words among them: by
dev-set speakers to choose the thresholds, by test-set speakers to judge
them.  Each word's threshold is the lowest at which its own false accepts on
the dev sequences are no more than 1/budget of the times it is said.
--fast: for a decision every 80 ms.  Prints the list for tv/hw.py and writes
it next to the weights (thresholds.json, or thresholds_fast.json)."""
import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np
from tv import frontend, hw, data, model

args = [a for a in sys.argv[1:] if not a.startswith("--")]
opt = dict((a[2:].split("=") + ["1"])[:2] for a in sys.argv[1:] if a.startswith("--"))
gap, n_seq, budget = float(opt.get("gap", 1.2)), int(opt.get("n", 60)), float(opt.get("budget", 12))
fast = "fast" in opt
layers = hw.load_layers(args[0])
ncls = layers[-1][0].shape[0]
words = list(range(2, ncls))
names = data.CLASSES
if fast:
    layers = [(w, b, 1 if i == len(layers) - 2 else s, d) for i, (w, b, s, d) in enumerate(layers)]


def build(split, seed):
    d = np.load(os.path.join(data.CACHE, "audio_%s.npz" % split))
    rng = np.random.default_rng(seed)
    g = int(gap * 16000)
    xs, orders = [], []
    for _ in range(n_seq):
        order = rng.permutation(np.array(words + [1, 1, 1]))
        a = rng.standard_normal(g * len(order) + 16000) * 20
        for i, c in enumerate(order):
            clip = d["audio"][rng.choice(np.flatnonzero(d["label"] == c))].astype(np.float64)
            a[i * g:i * g + 16000] += clip * (8000.0 / max(1.0, np.abs(clip).max()))
        xs.append(np.clip(np.round(a), -32768, 32767).astype(np.int64))
        orders.append(order)
    cols = model.infer_int(layers, frontend.features(np.array(xs)), columns=True)
    s = np.zeros(cols.shape[:2], dtype=np.int64)
    out = []
    for t in range(cols.shape[2]):
        s = s - (s >> 2) + cols[:, :, t]
        out.append(s)
    first, step = model.column_frames([(l[0].shape[0], l[0].shape[2], l[2], l[3]) for l in layers])
    return np.stack(out, axis=1), (first + step * np.arange(cols.shape[2]) + 1) * 0.02, orders


def accepts(sc, thr):
    n = len(sc)
    armed = np.ones(n, dtype=bool)
    lastk = np.zeros(n, dtype=np.int64)
    ev = np.zeros(sc.shape[:2], dtype=np.int64)
    for t in range(sc.shape[1]):
        s = sc[:, t, :]
        bg = s[:, :2].max(1)
        kw = s[:, 2:].argmax(1) + 2
        margin = s[np.arange(n), kw] - bg
        over = margin > thr[kw]
        ev[:, t] = np.where(over & (armed | (kw != lastk)), kw, 0)
        lastk = np.where(ev[:, t] != 0, kw, lastk)
        armed = np.where(over, False, np.where(margin <= 0, True, armed))
    return ev


def judge(sc, times, orders, thr):
    ev = accepts(sc, np.asarray(thr, dtype=np.int64))
    heard, false = np.zeros(16, int), np.zeros(16, int)
    for s, order in enumerate(orders):
        events = [(times[t], int(k)) for t, k in enumerate(ev[s]) if k]
        used = set()
        for i, c in enumerate(order):
            if c < 2:
                continue
            for j, (t, k) in enumerate(events):
                if k == c and i * gap + 0.4 <= t < i * gap + 1.6 and j not in used:
                    heard[c] += 1
                    used.add(j)
                    break
        for j, (t, k) in enumerate(events):
            if j not in used:
                false[k] += 1
    return heard, false


dev, test = build("dev", 21), build("test", 22)
said = len(words) * n_seq


def show(tag, thr):
    for name, s in (("dev", dev), ("test", test)):
        h, f = judge(*s, thr)
        print("%-14s %-5s heard %3d/%d (%2.0f%%)  false accepts %3d | heard: %s | false: %s" % (
            tag, name, h.sum(), said, 100.0 * h.sum() / said, f.sum(),
            " ".join("%s %d" % (names[c], round(100.0 * h[c] / n_seq)) for c in words),
            " ".join("%s %d" % (names[c], f[c]) for c in words)), flush=True)


base = hw.THRESHOLD
show("one, %d" % base, np.full(16, base))
thr = np.full(16, base)
for c in words:
    for v in range(1024, 40001, 512):
        t = thr.copy()
        t[c] = v
        if judge(*dev, t)[1][c] <= n_seq / budget:
            break
    thr[c] = v
show("per word", thr)
lst = [None, None] + [int(max(2048, thr[c])) for c in words]
print("thresholds:", lst)
out = os.path.join(os.path.dirname(args[0]), "thresholds_fast.json" if fast else "thresholds.json")
json.dump(lst, open(out, "w"))
print("written to", out)
