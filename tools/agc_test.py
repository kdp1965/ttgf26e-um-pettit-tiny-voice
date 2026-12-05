"""agc_test.py [WEIGHTS.npz] [--gap=1.2] [--n=40] [--noise=2]
How well the chip's reference model hears continuous speech at different
microphone levels, with a fixed gain and with the automatic gain (tv/frontend.py
agc_samples, the same arithmetic as the RTL).  The microphone's 24-bit words
are built from test-set speech scaled to a given peak level, over a noise
floor of `noise` units of the top 16 bits."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np
from tv import frontend, hw, data, model

args = [a for a in sys.argv[1:] if not a.startswith("--")]
opt = dict(a[2:].split("=") for a in sys.argv[1:] if a.startswith("--"))
gap, n_seq, floor = float(opt.get("gap", 1.2)), int(opt.get("n", 40)), float(opt.get("noise", 2))
weights = args[0] if args else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "runs", "s64-multi", "weights.npz")
layers = hw.load_layers(weights)
d = np.load(os.path.join(data.CACHE, "audio_test.npz"))


def sequences(peak_db, seed=5):
    """n_seq sequences of the seven words: (24-bit words, the order of the words)."""
    rng = np.random.default_rng(seed)
    g = int(gap * 16000)
    peak = 32767.0 * 10 ** (peak_db / 20.0)
    w, orders = [], []
    for _ in range(n_seq):
        order = rng.permutation(np.arange(2, 9))
        audio = rng.standard_normal(g * 7 + 16000) * floor
        for i, c in enumerate(order):
            clip = d["audio"][rng.choice(np.flatnonzero(d["label"] == c))].astype(np.float64)
            audio[i * g:i * g + 16000] += clip * (peak / max(1.0, np.abs(clip).max()))
        w.append(np.clip(np.round(audio * 256.0), -(1 << 23), (1 << 23) - 1).astype(np.int64))
        orders.append(order)
    return np.array(w), orders


def running_scores(x):
    """x: 16-bit samples (sequences, samples).  The chip's running scores at
    every decision: (sequences, decisions, classes), and each decision's time in
    seconds.  (Vectorized: the first columns have no zero history before them,
    which the chip's do; that is the same for everything compared here.)"""
    feats = frontend.features(x)
    cols = model.infer_int(layers, feats, columns=True)             # (n, classes, columns)
    s = np.zeros(cols.shape[:2], dtype=np.int64)
    out = []
    for t in range(cols.shape[2]):
        s = s - (s >> 2) + cols[:, :, t]
        out.append(s)
    first, step = model.column_frames([(l[0].shape[0], l[0].shape[2], l[2], l[3]) for l in layers])
    return np.stack(out, axis=1), (first + step * np.arange(cols.shape[2]) + 1) * 0.02


def accepts(sc, thr):
    """The chip's accept rule.  thr: one threshold, or one per class.  Returns
    (sequences, decisions): the class accepted at each decision, 0 = none."""
    n = len(sc)
    thr = np.asarray(thr, dtype=np.int64) if np.ndim(thr) else np.full(16, int(thr))      # indexed by class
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


def count(ev, times, orders):
    """(heard per class, said per class, other accepts)."""
    heard, said, other = np.zeros(16, dtype=int), np.zeros(16, dtype=int), 0
    for s, order in enumerate(orders):
        events = [(times[t], int(k)) for t, k in enumerate(ev[s]) if k]
        used = set()
        for i, c in enumerate(order):
            said[c] += 1
            for j, (t, k) in enumerate(events):
                if k == c and i * gap + 0.4 <= t < i * gap + 1.6 and j not in used:
                    heard[c] += 1
                    used.add(j)
                    break
        other += len(events) - len(used)
    return heard, said, other


def score(x, orders, thr=None):
    sc, times = running_scores(x)
    h, s, o = count(accepts(sc, hw.THRESHOLD if thr is None else thr), times, orders)
    return h.sum(), s.sum(), o


if __name__ == "__main__":
    print("a word every %.1f s, %d words per row, noise floor %.0f; heard %% (other accepts)" % (gap, 7 * n_seq, floor))
    cols = [("best fixed", ("best", 0)), ("x1", ("fixed", 0)), ("x64", ("fixed", 6))]
    cols += [("auto %s" % k, ("agc", v)) for k, v in frontend.AGC_VARIANTS.items()] if hasattr(frontend, "AGC_VARIANTS") else [("auto", ("agc", {}))]
    print("%-12s" % "peak dBFS" + "".join("%-14s" % c[0] for c in cols))
    for peak_db in (-6, -18, -30, -42, -54):
        w, orders = sequences(peak_db)
        row = "%-12d" % peak_db
        for name, (kind, p) in cols:
            if kind == "fixed":
                h, s, o = score(np.clip(w >> (8 - p), -32768, 32767), orders)
            elif kind == "best":
                h, s, o = max(score(np.clip(w >> (8 - g), -32768, 32767), orders) for g in (0, 2, 4, 6))
            else:
                x, g = frontend.agc_samples(w, **p)
                h, s, o = score(x, orders)
            row += "%-14s" % ("%3.0f%% (%d)" % (100.0 * h / s, o))
        print(row, flush=True)
