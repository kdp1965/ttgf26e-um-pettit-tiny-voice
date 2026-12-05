"""The audio front end as integer arithmetic: what the chip will compute, bit
for bit.  16 kHz signed 16-bit samples in, one row of 16 unsigned 8-bit band
levels out every 20 ms (50 frames a second).

Per sample, for each of the 16 bands, one two-pole band-pass filter:

    d    = (x[n] - x[n-2]) << 4                       zeros at 0 Hz and 8 kHz
    y[n] = (B0*d + A1*y[n-1] + A2*y[n-2] + 2^13) >> 14     coefficients in Q14
    acc += |y[n]| >> 4

Every 320 samples: level = log2(acc) in 1/8 octave steps (the position of
the leading one, then the next three bits), minus 48, limited to 0..255; then
acc = 0.  Shifts are arithmetic (they round toward minus infinity).

`features` is the vectorized form used for training, `features_ref` a plain
one-sample-at-a-time form of the same thing that the RTL can be written from.
"""
import math
import numpy as np

FS = 16000
HOP = 320            # samples per frame: 20 ms
BANDS = 16
F_LO, F_HI = 200.0, 6000.0
Q = 14               # coefficient fraction bits
LOG_OFFSET = 48      # 2^6 in 1/8 octave steps


def _mel(f):
    return 2595.0 * math.log10(1.0 + f / 700.0)


def _imel(m):
    return 700.0 * (10.0 ** (m / 2595.0) - 1.0)


def coefficients():
    """(B0, A1, A2) per band, Q14 integers.  Centres are mel-spaced from F_LO
    to F_HI and each band is as wide as the distance between its neighbours'
    centres, so the bands overlap at about half height."""
    edges = [_imel(_mel(F_LO) + (_mel(F_HI) - _mel(F_LO)) * i / (BANDS - 1)) for i in range(-1, BANDS + 1)]
    out = []
    for i in range(1, BANDS + 1):
        fc = edges[i]
        bw = (edges[i + 1] - edges[i - 1]) / 2.0
        r = math.exp(-math.pi * bw / FS)
        w = 2.0 * math.pi * fc / FS
        a1 = 2.0 * r * math.cos(w)
        a2 = -r * r
        b0 = (1.0 - r * r) / 2.0
        out.append((round(b0 * (1 << Q)), round(a1 * (1 << Q)), round(a2 * (1 << Q))))
    return out


COEF = coefficients()
CENTRES = [_imel(_mel(F_LO) + (_mel(F_HI) - _mel(F_LO)) * i / (BANDS - 1)) for i in range(BANDS)]


def mic_sample(word24, gain):
    """The 16-bit sample the chip makes of a microphone's 24-bit word: gain
    0..3 is x1, x4, x16, x64 (the 16 bits that start 0, 2, 4 or 6 below the
    top), limited to the 16-bit range.  Works on integers and on arrays."""
    v = np.asarray(word24, dtype=np.int64) >> (8 - 2 * gain)
    return np.clip(v, -32768, 32767)


AGC_BLOCK = 32           # samples between gain changes (2 ms)
AGC_HI = 0x6000          # a block with a sample this large: one step down
AGC_LO = 0x1000          # a block with no sample this large is quiet
AGC_VARIANTS = {"1 s": dict(release=500), "2 s": dict(release=1000), "4 s": dict(release=2000)}     # for tools/agc_test.py


def agc_samples(word24, release=250, g0=3, gmax=6, hi=AGC_HI, lo=AGC_LO):
    """The 16-bit samples with the automatic gain, as the chip makes them.
    The gain is 2^g, g = 0..gmax (6 dB steps), and changes only between
    blocks of 32 samples: one step down after a block with a sample at or
    above AGC_HI, one step up after `release` blocks in a row with no sample
    at or above AGC_LO.  word24: int array (..., samples).  Returns (samples,
    g per block)."""
    w = np.atleast_2d(np.asarray(word24, dtype=np.int64))
    n = w.shape[1] // AGC_BLOCK * AGC_BLOCK
    out = np.zeros((w.shape[0], w.shape[1]), dtype=np.int64)
    g = np.full(w.shape[0], g0, dtype=np.int64)
    q = np.zeros(w.shape[0], dtype=np.int64)
    gs = []
    for b in range(0, w.shape[1], AGC_BLOCK):
        x = np.clip(w[:, b:b + AGC_BLOCK] >> (8 - g)[:, None], -32768, 32767)
        out[:, b:b + AGC_BLOCK] = x
        gs.append(g.copy())
        m = np.where(x < 0, ~x, x).max(axis=1)          # the magnitude as the chip takes it: ones' complement
        hot, warm = m >= hi, m >= lo
        q = np.where(warm, 0, q + 1)
        up = q >= release
        g = np.where(hot, np.maximum(g - 1, 0), np.where(up, np.minimum(g + 1, gmax), g))
        q = np.where(up, 0, q)
    out = out if np.ndim(word24) > 1 else out[0]
    return out, np.array(gs).T


def log2_q3(acc):
    """log2 of a non-negative integer in 1/8 octave steps: 8*e + the three
    bits after the leading one; 0 for 0."""
    if acc <= 0:
        return 0
    e = acc.bit_length() - 1
    m = ((acc << 3) >> e) & 7
    return 8 * e + m


def features_ref(x):
    """x: a sequence of signed 16-bit samples.  Returns a list of frames, each
    a list of BANDS levels.  The reference: one sample at a time."""
    y1 = [0] * BANDS
    y2 = [0] * BANDS
    acc = [0] * BANDS
    x1 = x2 = 0
    frames = []
    for n, xn in enumerate(x):
        xn = int(xn)
        d = (xn - x2) << 4
        for k, (b0, a1, a2) in enumerate(COEF):
            y = (b0 * d + a1 * y1[k] + a2 * y2[k] + (1 << (Q - 1))) >> Q
            y2[k] = y1[k]
            y1[k] = y
            acc[k] += abs(y) >> 4
        x2 = x1
        x1 = xn
        if n % HOP == HOP - 1:
            frames.append([min(255, max(0, log2_q3(a) - LOG_OFFSET)) for a in acc])
            acc = [0] * BANDS
    return frames


def features(x):
    """x: int array (clips, samples).  Returns uint8 (clips, frames, BANDS)."""
    x = np.asarray(x, dtype=np.int64)
    n_clips, n = x.shape
    b0 = np.array([c[0] for c in COEF], dtype=np.int64)
    a1 = np.array([c[1] for c in COEF], dtype=np.int64)
    a2 = np.array([c[2] for c in COEF], dtype=np.int64)
    y1 = np.zeros((n_clips, BANDS), dtype=np.int64)
    y2 = np.zeros_like(y1)
    acc = np.zeros_like(y1)
    half = 1 << (Q - 1)
    frames = n // HOP
    out = np.zeros((n_clips, frames, BANDS), dtype=np.uint8)
    d = np.zeros_like(x)
    d[:, :2] = x[:, :2]
    d[:, 2:] = x[:, 2:] - x[:, :-2]
    d <<= 4
    for t in range(frames * HOP):
        y = (d[:, t:t + 1] * b0 + y1 * a1 + y2 * a2 + half) >> Q
        y2 = y1
        y1 = y
        acc += np.abs(y) >> 4
        if t % HOP == HOP - 1:
            out[:, t // HOP, :] = _log_level(acc)
            acc[:] = 0
    return out


def _log_level(acc):
    a = np.maximum(acc, 1)
    e = np.floor(np.log2(a.astype(np.float64))).astype(np.int64)
    # float log2 can be one off at exact powers of two for large values: fix up
    e = np.where((np.int64(1) << e) > a, e - 1, e)
    e = np.where((np.int64(1) << (e + 1)) <= a, e + 1, e)
    m = ((a << 3) >> e) & 7
    v = np.where(acc > 0, 8 * e + m, 0) - LOG_OFFSET
    return np.clip(v, 0, 255).astype(np.uint8)


if __name__ == "__main__":
    import time
    rng = np.random.default_rng(1)
    print("band  centre Hz    B0     A1     A2")
    for k, c in enumerate(COEF):
        print("%3d  %8.0f  %5d %6d %6d" % (k, CENTRES[k], *c))
    # the two forms agree
    x = (rng.standard_normal((3, 16000)) * 3000).astype(np.int64).clip(-32768, 32767)
    x[1] = (20000 * np.sin(2 * np.pi * 1000 * np.arange(16000) / FS)).astype(np.int64)
    x[2] //= 300
    f = features(x)
    for i in range(3):
        assert f[i].tolist() == features_ref(x[i]), i
    print("vectorized == reference on 3 clips")
    # response: a tone at each centre, and the largest filter state seen
    t = np.arange(16000)
    tones = np.stack([(8000 * np.sin(2 * np.pi * fc * t / FS)).astype(np.int64) for fc in CENTRES])
    ft = features(tones)
    print("tone at each centre -> the band that is loudest:", ft[:, 25, :].argmax(axis=1).tolist())
    print("its level:", ft[:, 25, :].max(axis=1).tolist())
    full = np.stack([(32767 * np.sign(np.sin(2 * np.pi * fc * t / FS))).astype(np.int64) for fc in CENTRES])
    print("full-scale square waves -> largest level:", features(full).max(), " silence ->", features(np.zeros((1, 16000))).max())
    t0 = time.time()
    features(rng.integers(-3000, 3000, (2048, 16000)))
    print("2048 clips of 1 s: %.1f s" % (time.time() - t0))
