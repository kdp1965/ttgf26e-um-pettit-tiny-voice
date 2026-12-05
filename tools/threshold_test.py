"""threshold_test.py [WEIGHTS.npz] [--gap=1.2] [--n=60]
Would a threshold per word do better than one for all?  Sequences of the seven
words with three other ("unknown") words among them, by dev-set speakers to
choose the thresholds and by test-set speakers to judge them.  An accept
counts as heard if it is the word being said; anything else is a false accept."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np
from tv import frontend, hw, data, model
import agc_test as T

opt = dict(a[2:].split("=") for a in sys.argv[1:] if a.startswith("--"))
gap, n_seq = float(opt.get("gap", 1.2)), int(opt.get("n", 60))
T.gap = gap


def build(split, seed):
    d = np.load(os.path.join(data.CACHE, "audio_%s.npz" % split))
    rng = np.random.default_rng(seed)
    g = int(gap * 16000)
    xs, orders = [], []
    for _ in range(n_seq):
        order = rng.permutation(np.array([2, 3, 4, 5, 6, 7, 8, 1, 1, 1]))
        audio = rng.standard_normal(g * 10 + 16000) * 20
        for i, c in enumerate(order):
            clip = d["audio"][rng.choice(np.flatnonzero(d["label"] == c))].astype(np.float64)
            audio[i * g:i * g + 16000] += clip * (8000.0 / max(1.0, np.abs(clip).max()))
        xs.append(np.clip(np.round(audio), -32768, 32767).astype(np.int64))
        orders.append(order)
    sc, times = T.running_scores(np.array(xs))
    return sc, times, orders


def judge(sc, times, orders, thr):
    ev = T.accepts(sc, thr)
    heard = np.zeros(16, dtype=int)
    false = np.zeros(16, dtype=int)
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


dev = build("dev", 21)
test = build("test", 22)
said = 7 * n_seq
base = hw.THRESHOLD
names = data.CLASSES


def show(tag, thr):
    for name, s in (("dev", dev), ("test", test)):
        h, f = judge(*s, thr)
        print("%-22s %-5s heard %3d/%d (%2.0f%%)  false accepts %3d   per word heard: %s   false: %s" % (
            tag, name, h.sum(), said, 100.0 * h.sum() / said, f.sum(),
            " ".join("%s %d" % (names[c], round(100.0 * h[c] / n_seq)) for c in range(2, 9)),
            " ".join("%s %d" % (names[c], f[c]) for c in range(2, 9))))


show("one threshold %d" % base, base)

# ---- one threshold per word, chosen on the dev sequences: each word's own, the
# lowest at which its false accepts are no more than a twelfth of the times it is said
grid = list(range(1024, 20481, 512))
thr = np.full(16, base)
for c in range(2, 9):
    best = None
    for v in grid:
        t = thr.copy()
        t[c] = v
        h, f = judge(*dev, t)
        if f[c] <= n_seq / 12.0:
            best = v
            break
    thr[c] = best if best is not None else grid[-1]
print("per word:", " ".join("%s %d" % (names[c], thr[c]) for c in range(2, 9)))
show("per word", thr)

# ---- for comparison: single thresholds with about the same false accepts
for v in (base - 1536, base - 1024, base - 512, base + 512, base + 1024):
    show("one threshold %d" % v, v)
