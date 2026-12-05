"""rate_test.py [--gap=1.2] [--n=60]
Would deciding every 80 ms do better than every 160 ms?  The last convolution
layer has stride 2; run with stride 1 it gives a column of scores twice as
often from the same weights.  Sequences of the seven words with three other
words among them, by test-set speakers, for a range of thresholds: words
heard against false accepts.

  160 ms          the chip as it is:             s = s - s/4 + new, every 160 ms
  80 ms, /4       twice as often, same update:   the score's memory is half as long
  80 ms, /8       twice as often, s = s - s/8 + new: the same memory (scores about
                  twice as large, so the thresholds are twice as large too)

Also: how much the result depends on where the words fall against the frames."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np
from tv import frontend, hw, data, model
import agc_test as T

opt = dict(a[2:].split("=") for a in sys.argv[1:] if a.startswith("--"))
gap, n_seq = float(opt.get("gap", 1.2)), int(opt.get("n", 60))
T.gap = gap
layers = T.layers
fast = [(w, b, 1 if i == len(layers) - 2 else s, d) for i, (w, b, s, d) in enumerate(layers)]


def audio(split, seed, shift=0):
    d = np.load(os.path.join(data.CACHE, "audio_%s.npz" % split))
    rng = np.random.default_rng(seed)
    g = int(gap * 16000)
    xs, orders = [], []
    for _ in range(n_seq):
        order = rng.permutation(np.array([2, 3, 4, 5, 6, 7, 8, 1, 1, 1]))
        a = rng.standard_normal(g * 10 + 16000 + 4000) * 20
        for i, c in enumerate(order):
            clip = d["audio"][rng.choice(np.flatnonzero(d["label"] == c))].astype(np.float64)
            a[shift + i * g:shift + i * g + 16000] += clip * (8000.0 / max(1.0, np.abs(clip).max()))
        xs.append(np.clip(np.round(a), -32768, 32767).astype(np.int64))
        orders.append(order)
    return frontend.features(np.array(xs)), orders


def scores(feats, lay, shift):
    cols = model.infer_int(lay, feats, columns=True)
    s = np.zeros(cols.shape[:2], dtype=np.int64)
    out = []
    for t in range(cols.shape[2]):
        s = s - (s >> shift) + cols[:, :, t]
        out.append(s)
    first, step = model.column_frames([(l[0].shape[0], l[0].shape[2], l[2], l[3]) for l in lay])
    return np.stack(out, axis=1), (first + step * np.arange(cols.shape[2]) + 1) * 0.02


def judge(sc, times, orders, thr, t0=0.0):
    ev = T.accepts(sc, thr)
    heard = false = 0
    for s, order in enumerate(orders):
        events = [(times[t] - t0, int(k)) for t, k in enumerate(ev[s]) if k]
        used = set()
        for i, c in enumerate(order):
            if c < 2:
                continue
            for j, (t, k) in enumerate(events):
                if k == c and i * gap + 0.4 <= t < i * gap + 1.6 and j not in used:
                    heard += 1
                    used.add(j)
                    break
        false += len(events) - len(used)
    return heard, false


VARIANTS = [("160 ms", layers, 2, 1), ("80 ms, /4", fast, 2, 1), ("80 ms, /8", fast, 3, 2)]
said = 7 * n_seq
feats, orders = audio("test", 22)
print("%d words by test-set speakers, one every %.1f s; heard %% (false accepts)" % (said, gap))
print("%-12s" % "threshold" + "".join("%-14s" % v[0] for v in VARIANTS))
cache = [scores(feats, lay, sh) for _, lay, sh, _ in VARIANTS]
for thr in (3072, 4096, 4608, 5120, 6144, 7168, 8192, 10240):
    row = "%-12d" % thr
    for (name, lay, sh, mul), (sc, times) in zip(VARIANTS, cache):
        h, f = judge(sc, times, orders, thr * mul)
        row += "%-14s" % ("%3.0f%% (%d)" % (100.0 * h / said, f))
    print(row + ("   (thresholds x2 for /8)" if thr == 3072 else ""), flush=True)

# ---- the same words moved against the frames: 0 to 140 ms later, in steps of 20 ms
print("\nthe same words started later; heard %% (false accepts) at threshold 6144 (x2 for /8)")
print("%-12s" % "shift" + "".join("%-14s" % v[0] for v in VARIANTS))
tot = [[], [], []]
for k in range(8):
    shift = k * 320
    feats, orders = audio("test", 22, shift)
    row = "%-12s" % ("%d ms" % (k * 20))
    for i, (name, lay, sh, mul) in enumerate(VARIANTS):
        sc, times = scores(feats, lay, sh)
        h, f = judge(sc, times, orders, 6144 * mul, shift / 16000.0)
        tot[i].append(100.0 * h / said)
        row += "%-14s" % ("%3.0f%% (%d)" % (100.0 * h / said, f))
    print(row, flush=True)
print("%-12s" % "spread" + "".join("%-14s" % ("%.0f to %.0f%%" % (min(t), max(t))) for t in tot))
