"""The training data: which clips, how they are split, how they are augmented,
and the cached band-level features the network trains on.

    python -m tv.data index      data/mswc_index.csv from the corpus split list
    python -m tv.data audio      decode every clip once -> data/cache/audio_<split>.npz
    python -m tv.data features   augment, run the front end -> data/cache/feat_<split>.npz
    python -m tv.data stream     three-second windows of one to three words -> data/cache/stream_<split>.npz

Sources:
  Speech Commands v0.02 (data/speech_commands): "on", "off", 33 other words
      for the unknown class, and background noise.  Its own validation and
      testing lists (split by speaker) are used.
  Multilingual Spoken Words Corpus, English (data/mswc): the five colours,
      "off", and about 150 other words for the unknown class.  Split by a hash
      of the speaker id, so no speaker is in two splits.
"""
import csv, glob, hashlib, os, sys
from multiprocessing import Pool
import numpy as np

from . import frontend

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DATA = os.path.join(ROOT, "data")
# The word set: the environment variable TV_SET chooses another than the first
# (the color words), with its own caches.  "colors14": three more colors, and
# "start" and "stop" (which a flash image can give the actions of "on" and "off").
SET = os.environ.get("TV_SET", "")
CACHE = os.path.join(DATA, "cache" + ("_" + SET if SET else ""))
CLASSES = ["silence", "unknown", "red", "green", "blue", "yellow", "white", "on", "off"]
if SET == "colors14":
    CLASSES += ["pink", "purple", "orange", "start", "stop"]
elif SET:
    raise SystemExit("unknown word set: " + SET)
N = 16000
SC_UNKNOWN_CAP = 1200       # clips per unknown word and split kept from Speech Commands
MSWC_UNKNOWN_CAP = 400      # the same for the spoken words corpus (150 words)
SPLITS = ("train", "dev", "test")
# said exactly like a keyword, so not usable as "unknown": "blew" = "blue", "read" is often "red"
HOMOPHONES = {"blew", "read"}


def label_of(word):
    return CLASSES.index(word) if word in CLASSES else 1


def mswc_split(speaker):
    h = int(hashlib.sha1(speaker.encode()).hexdigest()[:8], 16) % 100
    return "train" if h < 80 else "dev" if h < 90 else "test"


def make_index():
    words = set(os.listdir(os.path.join(DATA, "mswc")))
    n = 0
    with open(os.path.join(DATA, "mswc_splits", "en_splits.csv")) as f, \
            open(os.path.join(DATA, "mswc_index.csv"), "w") as g:
        next(f)
        for line in f:
            p = line.rstrip("\n").split(",")
            if p[2] in words and p[3] == "True":
                g.write("%s,%s,%s\n" % (p[1], p[2], p[4]))
                n += 1
    print(n, "clips indexed")


def clip_lists():
    """{split: [(path, word, source)]}"""
    out = {s: [] for s in SPLITS}
    sc = os.path.join(DATA, "speech_commands")
    val = set(open(os.path.join(sc, "validation_list.txt")).read().split())
    tst = set(open(os.path.join(sc, "testing_list.txt")).read().split())
    count = {}
    for path in sorted(glob.glob(os.path.join(sc, "*", "*.wav"))):
        word = os.path.basename(os.path.dirname(path))
        if word.startswith("_"):
            continue
        rel = word + "/" + os.path.basename(path)
        split = "dev" if rel in val else "test" if rel in tst else "train"
        if label_of(word) == 1:
            k = (word, split)
            count[k] = count.get(k, 0) + 1
            if count[k] > SC_UNKNOWN_CAP * (1.0 if split == "train" else 0.15):
                continue
        out[split].append((path, word, "sc"))
    count = {}
    with open(os.path.join(DATA, "mswc_index.csv")) as f:
        for link, word, speaker in csv.reader(f):
            path = os.path.join(DATA, "mswc", link)
            if word in HOMOPHONES or not os.path.exists(path):
                continue
            split = mswc_split(speaker)
            if label_of(word) == 1:
                k = (word, split)
                count[k] = count.get(k, 0) + 1
                if count[k] > MSWC_UNKNOWN_CAP * (1.0 if split == "train" else 0.15):
                    continue
            out[split].append((path, word, "mswc"))
    return out


def load(path):
    """One clip as 16000 int16 samples at 16 kHz, centred if it is shorter."""
    import soundfile as sf
    from scipy.signal import resample_poly
    x, fs = sf.read(path, dtype="float32", always_2d=True)
    x = x[:, 0]
    if fs != 16000:
        x = resample_poly(x, 16000, fs)
    x = np.clip(np.round(x * 32767.0), -32768, 32767).astype(np.int16)
    if len(x) >= N:
        o = (len(x) - N) // 2
        return x[o:o + N]
    y = np.zeros(N, dtype=np.int16)
    o = (N - len(x)) // 2
    y[o:o + len(x)] = x
    return y


def _load_safe(path):
    try:
        return load(path)
    except Exception as e:                      # a damaged file: skip it
        sys.stderr.write("skipped %s: %s\n" % (path, e))
        return None


def make_audio():
    os.makedirs(CACHE, exist_ok=True)
    lists = clip_lists()
    with Pool(14) as pool:
        for split in SPLITS:
            items = lists[split]
            clips = pool.map(_load_safe, [p for p, _, _ in items], chunksize=256)
            ok = [i for i, c in enumerate(clips) if c is not None]
            audio = np.stack([clips[i] for i in ok])
            label = np.array([label_of(items[i][1]) for i in ok], dtype=np.int8)
            word = np.array([items[i][1] for i in ok])
            source = np.array([items[i][2] for i in ok])
            np.savez(os.path.join(CACHE, "audio_%s.npz" % split), audio=audio, label=label, word=word, source=source)
            print(split, len(ok), "clips;", " ".join("%s %d" % (c, (label == i).sum()) for i, c in enumerate(CLASSES)))
    noise = [load_full(p) for p in sorted(glob.glob(os.path.join(DATA, "speech_commands", "_background_noise_", "*.wav")))]
    np.savez(os.path.join(CACHE, "noise.npz"), **{"n%d" % i: x for i, x in enumerate(noise)})


def load_full(path):
    import soundfile as sf
    x, fs = sf.read(path, dtype="int16")
    assert fs == 16000
    return x


# ---- augmentation ---------------------------------------------------------

def db(x):
    return 10.0 ** (x / 20.0)


def augment(audio, noise, rng, clean=False):
    """audio: int16 (clips, N).  Returns int16 of the same shape: each clip
    shifted in time, set to a random level, mixed with background noise at a
    random signal-to-noise ratio and with a low noise floor (the microphone's
    own).  clean=True: no background noise and only a small shift."""
    out = np.empty_like(audio)
    for i in range(len(audio)):
        x = audio[i].astype(np.float64)
        s = int(rng.integers(-800, 801)) if clean else int(rng.integers(-2400, 2401))
        if s > 0:
            x = np.concatenate([np.zeros(s), x[:-s]])
        elif s < 0:
            x = np.concatenate([x[-s:], np.zeros(-s)])
        peak = max(1.0, np.abs(x).max())
        level = db(rng.uniform(-30.0, -1.0)) * 32767.0          # the clip's peak after scaling
        x *= level / peak
        rms = max(1.0, np.sqrt((x * x).mean()) * 2.5)           # speech is in less than half the second
        if not clean and rng.random() < 0.8:
            x += noise_clip(noise, rng) * rms * db(-rng.uniform(3.0, 30.0))
        x += rng.standard_normal(N) * 32767.0 * db(rng.uniform(-78.0, -58.0))
        out[i] = np.clip(np.round(x), -32768, 32767)
    return out


def noise_clip(noise, rng):
    """One second of background noise with rms 1."""
    n = noise[int(rng.integers(len(noise)))]
    o = int(rng.integers(0, len(n) - N))
    x = n[o:o + N].astype(np.float64)
    return x / max(1.0, np.sqrt((x * x).mean()))


def silence(count, noise, rng):
    """Clips with no speech: background noise at any level, or just the floor."""
    out = np.empty((count, N), dtype=np.int16)
    for i in range(count):
        x = rng.standard_normal(N) * 32767.0 * db(rng.uniform(-78.0, -58.0))
        if rng.random() < 0.85:
            x += noise_clip(noise, rng) * 32767.0 * db(rng.uniform(-60.0, -8.0))
        out[i] = np.clip(np.round(x), -32768, 32767)
    return out


def _feat_job(args):
    split, variant, clean = args
    d = np.load(os.path.join(CACHE, "audio_%s.npz" % split))
    nz = np.load(os.path.join(CACHE, "noise.npz"))
    noise = [nz[k] for k in nz.files]
    rng = np.random.default_rng([SPLITS.index(split), variant, int(clean)])
    audio, label = d["audio"], d["label"]
    n_sil = max(200, len(audio) // 12)
    x = np.concatenate([augment(audio, noise, rng, clean), silence(n_sil, noise, rng)])
    y = np.concatenate([label, np.zeros(n_sil, dtype=np.int8)])
    src = np.concatenate([d["source"], np.array(["noise"] * n_sil)])
    word = np.concatenate([d["word"], np.array(["_silence_"] * n_sil)])
    f = np.concatenate([frontend.features(x[i:i + 2048]) for i in range(0, len(x), 2048)])
    return f, y, src, word


def make_features(train_variants=8):
    jobs = [("train", v, False) for v in range(train_variants)]
    jobs += [("dev", 0, False), ("dev", 1, True), ("test", 0, False), ("test", 1, True)]
    with Pool(12) as pool:
        res = pool.map(_feat_job, jobs)
    def save(name, parts):
        np.savez(os.path.join(CACHE, "feat_%s.npz" % name), x=np.concatenate([p[0] for p in parts]),
                 y=np.concatenate([p[1] for p in parts]), source=np.concatenate([p[2] for p in parts]),
                 word=np.concatenate([p[3] for p in parts]))
        print(name, sum(len(p[0]) for p in parts), "examples")
    save("train", res[:train_variants])
    save("dev_noisy", [res[train_variants]])
    save("dev_clean", [res[train_variants + 1]])
    save("test_noisy", [res[train_variants + 2]])
    save("test_clean", [res[train_variants + 3]])


# ---- three-second windows, as the chip hears them --------------------------

WIN = 48000                 # samples in a window: 150 frames
MAXW = 3                    # words in a window, at most


def stream_window(clips, noise, rng, clean):
    """One to three clips one after the other in three seconds of background.
    Returns the window (int16) and the frame at which each clip starts (-999
    for none; a clip may start before the window or run past its end)."""
    x = np.zeros(WIN)
    starts = [-999] * MAXW
    start = int(rng.integers(-6400, 20801))             # the first: -0.4 s .. 1.3 s
    rms = 0.0
    for i, clip in enumerate(clips):
        c = clip.astype(np.float64)
        peak = max(1.0, np.abs(c).max())
        c *= db(rng.uniform(-30.0, -1.0)) * 32767.0 / peak
        rms = max(rms, np.sqrt((c * c).mean()) * 2.5)
        a, b = max(0, start), min(WIN, start + N)
        if b > a:
            x[a:b] += c[a - start:b - start]
        starts[i] = start // frontend.HOP
        start += int(rng.integers(11200, 20801))        # the next word 0.7 s .. 1.3 s later
    if clips:
        level = max(1.0, rms) * db(-rng.uniform(3.0, 30.0))
    else:
        level = 32767.0 * db(rng.uniform(-60.0, -8.0))
    if (not clips and rng.random() < 0.85) or (clips and not clean and rng.random() < 0.8):
        n = noise[int(rng.integers(len(noise)))]
        o = int(rng.integers(0, len(n) - WIN))
        seg = n[o:o + WIN].astype(np.float64)
        x += seg / max(1.0, np.sqrt((seg * seg).mean())) * level
    x += rng.standard_normal(WIN) * 32767.0 * db(rng.uniform(-78.0, -58.0))
    return np.clip(np.round(x), -32768, 32767).astype(np.int16), starts


def _stream_job(args):
    split, variant, clean = args
    d = np.load(os.path.join(CACHE, "audio_%s.npz" % split))
    nz = np.load(os.path.join(CACHE, "noise.npz"))
    noise = [nz[k] for k in nz.files]
    rng = np.random.default_rng([SPLITS.index(split), variant, int(clean), 77])
    audio, label = d["audio"], d["label"]
    # a keyword as often as an unknown word among the words that follow the first
    kw = np.flatnonzero(label >= 2)
    n_sil = max(200, len(audio) // 12)
    feats, starts, labels = [], [], []
    for i in range(0, len(audio) + n_sil, 1024):
        ws = []
        for j in range(i, min(i + 1024, len(audio) + n_sil)):
            if j >= len(audio):
                ids = []
            else:
                extra = int(rng.choice([0, 1, 2], p=[0.4, 0.35, 0.25]))
                ids = [j] + [int(rng.choice(kw)) if rng.random() < 0.5 else int(rng.integers(len(audio))) for _ in range(extra)]
            w, st = stream_window([audio[k] for k in ids], noise, rng, clean)
            ws.append(w)
            starts.append(st)
            labels.append([int(label[k]) for k in ids] + [0] * (MAXW - len(ids)))
        feats.append(frontend.features(np.stack(ws)))
    return np.concatenate(feats), np.array(labels, dtype=np.int8), np.array(starts, dtype=np.int16)


def make_stream(train_variants=5):
    jobs = [("train", v, False) for v in range(train_variants)]
    jobs += [("dev", 0, False), ("dev", 1, True), ("test", 0, False), ("test", 1, True)]
    with Pool(5) as pool:
        res = pool.map(_stream_job, jobs)
    def save(name, parts):
        np.savez(os.path.join(CACHE, "stream_%s.npz" % name), x=np.concatenate([p[0] for p in parts]),
                 y=np.concatenate([p[1] for p in parts]), start=np.concatenate([p[2] for p in parts]))
        print(name, sum(len(p[0]) for p in parts), "windows")
    save("train", res[:train_variants])
    for i, name in enumerate(("dev_noisy", "dev_clean", "test_noisy", "test_clean")):
        save(name, [res[train_variants + i]])


if __name__ == "__main__":
    {"index": make_index, "audio": make_audio, "features": make_features, "stream": make_stream}[sys.argv[1]]()
