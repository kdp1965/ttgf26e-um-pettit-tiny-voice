"""noise_test.py [--gap=1.2] [--n=30]
How much steady background noise costs, and whether taking a tracked noise
floor away from every band (before the logarithm) gets some of it back,
with the weights as they are (no retraining).

Sequences of the seven words by test-set speakers, word peaks at -12 dBFS,
over noise of several kinds at several levels (the noise's rms against the
words' peak).  Columns:

  as it is        the chip's front end
  floor, 1/8      per band a floor that follows the band's sum down at once and
                  up slowly (1/64 per frame); the level is of sum - floor, but
                  not less than sum/8
  floor, 1/4      the same, not less than sum/4
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np
from scipy import signal
from tv import frontend, hw, data, model
import agc_test as T

opt = dict(a[2:].split("=") for a in sys.argv[1:] if a.startswith("--"))
gap, n_seq = float(opt.get("gap", 1.2)), int(opt.get("n", 30))
T.gap = gap
layers = T.layers
d = np.load(os.path.join(data.CACHE, "audio_test.npz"))
rec = np.load(os.path.join(data.CACHE, "noise.npz"))
rec = [rec[k].astype(np.float64) for k in rec.files]
PEAK = 8000.0


def sums(x):
    """The front end's band sums per frame, before the logarithm: (clips, frames, 16)."""
    F = frontend
    x = np.asarray(x, dtype=np.int64)
    b0 = np.array([c[0] for c in F.COEF], dtype=np.int64)
    a1 = np.array([c[1] for c in F.COEF], dtype=np.int64)
    a2 = np.array([c[2] for c in F.COEF], dtype=np.int64)
    y1 = np.zeros((x.shape[0], F.BANDS), dtype=np.int64)
    y2 = np.zeros_like(y1)
    acc = np.zeros_like(y1)
    half = 1 << (F.Q - 1)
    frames = x.shape[1] // F.HOP
    out = np.zeros((x.shape[0], frames, F.BANDS), dtype=np.int64)
    dd = np.zeros_like(x)
    dd[:, :2] = x[:, :2]
    dd[:, 2:] = x[:, 2:] - x[:, :-2]
    dd <<= 4
    for t in range(frames * F.HOP):
        y = (dd[:, t:t + 1] * b0 + y1 * a1 + y2 * a2 + half) >> F.Q
        y2 = y1
        y1 = y
        acc += np.abs(y) >> 4
        if t % F.HOP == F.HOP - 1:
            out[:, t // F.HOP, :] = acc
            acc[:] = 0
    return out


def levels(acc, keep=None, rise=6):
    """Band levels from the sums; with `keep` (3: 1/8, 2: 1/4) a tracked floor is taken away first."""
    if keep is None:
        return frontend._log_level(acc)
    out = np.zeros(acc.shape, dtype=np.uint8)
    floor = acc[:, 0, :].copy()
    for f in range(acc.shape[1]):
        a = acc[:, f, :]
        floor = np.minimum(floor + (floor >> rise) + 1, a)
        out[:, f, :] = frontend._log_level(np.maximum(a - floor, a >> keep))
    return out


def noise(kind, n, rng):
    if kind == "white":
        x = rng.standard_normal(n)
    elif kind == "pink":
        x = signal.lfilter([0.049922035, -0.095993537, 0.050612699, -0.004408786], [1, -2.494956002, 2.017265875, -0.522189400], rng.standard_normal(n))
    elif kind == "fan":
        b, a = signal.butter(2, 400 / 8000.0)
        x = signal.lfilter(b, a, rng.standard_normal(n)) + 0.3 * np.sin(2 * np.pi * 120 * np.arange(n) / 16000.0)
    else:                                   # recorded: a stretch of one of the training set's noises
        r = rec[int(rng.integers(len(rec)))]
        o = int(rng.integers(0, len(r) - n))
        x = r[o:o + n]
    return x / np.sqrt((x * x).mean())


def build(kind, snr_db, seed=5):
    rng = np.random.default_rng(seed)
    g = int(gap * 16000)
    xs, orders = [], []
    for _ in range(n_seq):
        order = rng.permutation(np.arange(2, 9))
        a = rng.standard_normal(g * 7 + 16000) * 4
        for i, c in enumerate(order):
            clip = d["audio"][rng.choice(np.flatnonzero(d["label"] == c))].astype(np.float64)
            a[i * g:i * g + 16000] += clip * (PEAK / max(1.0, np.abs(clip).max()))
        if kind != "none":
            a += noise(kind, len(a), rng) * PEAK * 10 ** (-snr_db / 20.0)
        xs.append(np.clip(np.round(a), -32768, 32767).astype(np.int64))
        orders.append(order)
    return sums(np.array(xs)), orders


def judge(feats, orders):
    cols = model.infer_int(layers, feats, columns=True)
    s = np.zeros(cols.shape[:2], dtype=np.int64)
    out = []
    for t in range(cols.shape[2]):
        s = s - (s >> 2) + cols[:, :, t]
        out.append(s)
    first, step = model.column_frames([(l[0].shape[0], l[0].shape[2], l[2], l[3]) for l in layers])
    times = (first + step * np.arange(cols.shape[2]) + 1) * 0.02
    h, sd, o = T.count(T.accepts(np.stack(out, axis=1), hw.THRESHOLD), times, orders)
    return 100.0 * h.sum() / sd.sum(), o


VARIANTS = [("as it is", None), ("floor, 1/8", 3), ("floor, 1/4", 2)]
print("%d words per row, one every %.1f s; heard %% (other accepts)" % (7 * n_seq, gap))
print("%-22s" % "noise, peak/noise" + "".join("%-16s" % v[0] for v in VARIANTS))
for kind, snrs in (("none", (0,)), ("white", (36, 24, 18)), ("pink", (36, 24, 18)), ("fan", (24, 12, 6)), ("recorded", (30, 24, 18))):
    for snr in snrs:
        acc, orders = build(kind, snr)
        row = "%-22s" % (kind if kind == "none" else "%s, %d dB" % (kind, snr))
        for name, keep in VARIANTS:
            row += "%-16s" % ("%3.0f%% (%d)" % judge(levels(acc, keep), orders))
        print(row, flush=True)
