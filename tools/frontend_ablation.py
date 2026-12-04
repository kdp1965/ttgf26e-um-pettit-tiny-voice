"""Which front end limits the accuracy?  The same clips and the same network,
with different features: the integer filter bank as it is, variants of it,
and FFT-based log-mel features as the reference.  Float training only."""
import sys, os, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np, torch, torch.nn.functional as F
from multiprocessing import Pool
from tv import data, frontend, model

def audio(args):
    split, variant, clean = args
    d = np.load(os.path.join(data.CACHE, "audio_%s.npz" % split)); nz = np.load(os.path.join(data.CACHE, "noise.npz"))
    noise = [nz[k] for k in nz.files]; rng = np.random.default_rng([data.SPLITS.index(split), variant, int(clean), 7])
    keep = ~np.isin(d["word"], ["blew", "read"])
    a, y = d["audio"][keep], d["label"][keep]
    n_sil = len(a) // 12
    return np.concatenate([data.augment(a, noise, rng, clean), data.silence(n_sil, noise, rng)]), np.concatenate([y, np.zeros(n_sil, dtype=np.int8)])

def bank(x, bands=16, poles=2, hop=320, bwscale=1.0):
    """float filter bank of the same form as frontend.features, with options"""
    import math
    x = x.astype(np.float64); n = x.shape[1]
    mel, imel = frontend._mel, frontend._imel
    edges = [imel(mel(200) + (mel(6000) - mel(200)) * i / (bands - 1)) for i in range(-1, bands + 1)]
    b0 = np.zeros(bands); a1 = np.zeros(bands); a2 = np.zeros(bands)
    for i in range(1, bands + 1):
        bw = (edges[i + 1] - edges[i - 1]) / 2 * bwscale; r = math.exp(-math.pi * bw / 16000); w = 2 * math.pi * edges[i] / 16000
        a1[i - 1] = 2 * r * math.cos(w); a2[i - 1] = -r * r; b0[i - 1] = (1 - r * r) / 2
    d = np.zeros_like(x); d[:, :2] = x[:, :2]; d[:, 2:] = x[:, 2:] - x[:, :-2]; d *= 16
    st = [[np.zeros((len(x), bands)), np.zeros((len(x), bands))] for _ in range(poles // 2)]
    xin = [[np.zeros((len(x), bands)), np.zeros((len(x), bands))] for _ in range(poles // 2)]
    acc = np.zeros((len(x), bands)); frames = n // hop; out = np.zeros((len(x), frames, bands))
    for t in range(frames * hop):
        y = d[:, t:t + 1] * b0 + st[0][0] * a1 + st[0][1] * a2
        st[0][1] = st[0][0]; st[0][0] = y
        for s in range(1, poles // 2):
            u = y
            y = (u - xin[s][1]) * b0 * 2 + st[s][0] * a1 + st[s][1] * a2
            xin[s][1] = xin[s][0]; xin[s][0] = u; st[s][1] = st[s][0]; st[s][0] = y
        acc += np.abs(y) / 16
        if t % hop == hop - 1:
            out[:, t // hop] = acc; acc[:] = 0
    return np.clip(np.floor(8 * np.log2(np.maximum(out * (320 / hop), 1))) - 48, 0, 255).astype(np.uint8)

def logmel(x, bands=16, hop=320, win=512):
    x = x.astype(np.float64); n = x.shape[1]
    frames = n // hop
    xp = np.concatenate([np.zeros((len(x), win - hop)), x], axis=1)
    idx = np.arange(win)[None, :] + hop * np.arange(frames)[:, None]
    spec = np.abs(np.fft.rfft(xp[:, idx] * np.hanning(win), axis=2))
    mel, imel = frontend._mel, frontend._imel
    pts = [imel(mel(120) + (mel(7000) - mel(120)) * i / (bands + 1)) for i in range(bands + 2)]
    f = np.arange(win // 2 + 1) * 16000 / win; fb = np.zeros((bands, len(f)))
    for i in range(bands):
        fb[i] = np.clip(np.minimum((f - pts[i]) / (pts[i + 1] - pts[i]), (pts[i + 2] - f) / (pts[i + 2] - pts[i + 1])), 0, None)
    e = spec @ fb.T
    return np.clip(np.floor(8 * np.log2(np.maximum(e, 1))) - 48, 0, 255).astype(np.uint8)

FE = {
    "bank16 (as is)": lambda x: frontend.features(x),
    "bank16 4-pole": lambda x: bank(x, 16, 4),
    "bank16 narrow": lambda x: bank(x, 16, 2, bwscale=0.5),
    "bank24": lambda x: bank(x, 24, 2),
    "bank16 10ms": lambda x: bank(x, 16, 2, hop=160),
    "logmel16": lambda x: logmel(x, 16),
    "logmel40": lambda x: logmel(x, 40),
    "logmel40 10ms": lambda x: logmel(x, 40, hop=160),
}
def feats(args):
    name, x = args
    return np.concatenate([FE[name](x[i:i + 1024]) for i in range(0, len(x), 1024)])

if __name__ == "__main__":
    names = sys.argv[1:] or list(FE)
    with Pool(6) as pool:
        (xa, ya), (xb, yb), (xc, yc), (xd, yd) = pool.map(audio, [("train", 0, False), ("train", 1, False), ("dev", 0, False), ("dev", 1, True)])
    xtr = np.concatenate([xa, xb]); ytr = np.concatenate([ya, yb]).astype(np.int64)
    def chunks(x): return [x[i:i + len(x) // 12 + 1] for i in range(0, len(x), len(x) // 12 + 1)]
    dev = torch.device("mps")
    for name in names:
        t0 = time.time()
        with Pool(12) as pool:
            ftr = np.concatenate(pool.map(feats, [(name, c) for c in chunks(xtr)]))
            fn = np.concatenate(pool.map(feats, [(name, c) for c in chunks(xc)])); fc = np.concatenate(pool.map(feats, [(name, c) for c in chunks(xd)]))
        torch.manual_seed(1)
        net = model.Net("strided", n_in=ftr.shape[2]).to(dev)
        if ftr.shape[1] > 60:      # 10 ms frames: one more stride-2 layer in front keeps the same span
            net = model.Net("strided10", n_in=ftr.shape[2]).to(dev)
        X = torch.tensor(ftr, dtype=torch.float32, device=dev); Y = torch.tensor(ytr, device=dev)
        freq = np.bincount(ytr, minlength=9); cw = torch.tensor((freq.mean() / freq) ** 0.5, dtype=torch.float32, device=dev)
        epochs = 16; opt = torch.optim.AdamW(net.parameters(), lr=2e-3, weight_decay=1e-4)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=2e-3, total_steps=epochs * (len(X) // 256), pct_start=0.1)
        for ep in range(epochs):
            net.train(); perm = torch.randperm(len(X), device=dev)
            for i in range(0, len(perm) - 255, 256):
                idx = perm[i:i + 256]
                loss = F.cross_entropy(net(X[idx]), Y[idx], weight=cw, label_smoothing=0.05)
                opt.zero_grad(); loss.backward(); opt.step(); sched.step()
        net.eval(); res = []
        for f, y in ((fn, yc), (fc, yd)):
            with torch.no_grad():
                p = torch.cat([net(torch.tensor(f[i:i + 4096], dtype=torch.float32, device=dev)).argmax(1).cpu() for i in range(0, len(f), 4096)]).numpy()
            kw = y > 1
            res += [(p == y).mean(), (p[kw] == y[kw]).mean(), (p[y == 1] > 1).mean()]
        print("%-16s %5d weights | noisy: acc %.3f keyword recall %.3f unknown->keyword %.3f | clean: acc %.3f recall %.3f fa %.3f | %.0f s" % (name, net.n_weights(), *res, time.time() - t0), flush=True)
