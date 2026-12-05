"""sequence_test.py WEIGHTS.npz... [--gap 1.0] [--n 40]
The chip's reference model (tv/hw.py, the same numbers as the RTL) on
continuous audio: sequences of the seven words by different test speakers,
one every `gap` seconds.  Counts the words accepted in their own time."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np
from tv import frontend, hw, data

args = [a for a in sys.argv[1:] if not a.startswith("--")]
opt = dict(a[2:].split("=") for a in sys.argv[1:] if a.startswith("--"))
gap, n_seq = float(opt.get("gap", 1.0)), int(opt.get("n", 40))
d = np.load(os.path.join(data.CACHE, "audio_test.npz"))
for path in args:
    layers = hw.load_layers(path)
    rng = np.random.default_rng(5)
    tot = {c: [0, 0] for c in range(2, 9)}
    wrong = 0
    for seq in range(n_seq):
        order = rng.permutation(np.arange(2, 9))
        g = int(gap * 16000)
        audio = rng.standard_normal(g * 7 + 16000) * 20
        for i, c in enumerate(order):
            clip = d["audio"][rng.choice(np.flatnonzero(d["label"] == c))].astype(np.float64)
            audio[i * g:i * g + 16000] += clip * (8000.0 / max(1.0, np.abs(clip).max()))
        feats = frontend.features(np.clip(audio, -32768, 32767)[None, :].astype(np.int64))[0]
        ref = hw.Stream(layers)
        events = []
        for f, fr in enumerate(feats):
            n0 = len(ref.log)
            ref.frame(fr)
            events += [(f * 0.02, it[2]) for it in ref.log[n0:] if it[0] == "S" and it[2]]
        used = set()
        for i, c in enumerate(order):
            tot[c][1] += 1
            for j, (t, k) in enumerate(events):
                if k == c and i * gap + 0.4 <= t < i * gap + 1.6 and j not in used:
                    tot[c][0] += 1
                    used.add(j)
                    break
        wrong += len(events) - len(used)
    a = sum(v[0] for v in tot.values()); b = sum(v[1] for v in tot.values())
    print("%-28s threshold %5d, a word every %.1f s: heard %d/%d (%.0f%%), other accepts %d | %s" % (
        os.path.dirname(path)[-28:], hw.THRESHOLD, gap, a, b, 100.0 * a / b, wrong,
        " ".join("%s %d" % (data.CLASSES[c], round(100 * v[0] / v[1])) for c, v in tot.items())))
