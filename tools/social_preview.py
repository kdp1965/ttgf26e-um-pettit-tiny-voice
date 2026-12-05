"""social_preview.py   Draws docs/social-preview.svg (1280 x 640): the picture is made from
the design's own numbers.  The spectrogram is the integer front end's output for three
words spoken by test-set speakers, and the dots are the 64 channels of each network layer.
Render:  rsvg-convert -w 1280 -h 640 docs/social-preview.svg -o docs/social-preview.png"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np
from tv import frontend, data, hw

W, H = 1280, 640
FONT = "Avenir Next, Helvetica Neue, Helvetica, Arial, sans-serif"
LEDS = [("red", "#ff4d5e"), ("green", "#3ddc84"), ("blue", "#4da3ff"), ("yellow", "#ffd84d"), ("white", "#f4f6ff")]

# ---- the real data: "red", "blue", "on" back to back, through the chip's front end ----
d = np.load(os.path.join(data.CACHE, "audio_test.npz"))
rng = np.random.default_rng(11)
clips = []
for c in (2, 4, 7):
    ids = np.flatnonzero(d["label"] == c)
    best = max(ids[:60], key=lambda i: np.abs(d["audio"][i].astype(np.int64)).max())
    a = d["audio"][best].astype(np.float64)
    clips.append(a * (12000.0 / max(1.0, np.abs(a).max())))
audio = np.concatenate([c[2400:13600] for c in clips]) + rng.standard_normal(3 * 11200) * 25
feat = frontend.features(np.clip(audio, -32768, 32767)[None, :].astype(np.int64))[0]      # (frames, 16)
feat = feat[:102]
lo, hi = np.percentile(feat, 8), feat.max()


def ramp(t):
    """dark violet -> magenta -> orange -> pale yellow"""
    stops = [(0.0, (22, 16, 48)), (0.35, (88, 28, 135)), (0.6, (214, 51, 132)), (0.82, (255, 140, 66)), (1.0, (255, 236, 170))]
    for (a, ca), (b, cb) in zip(stops[:-1], stops[1:]):
        if t <= b:
            u = (t - a) / (b - a)
            return "#%02x%02x%02x" % tuple(round(ca[i] + (cb[i] - ca[i]) * u) for i in range(3))
    return "#ffecaa"


o = []
o.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" font-family="%s">' % (W, H, W, H, FONT))
o.append('''<defs>
  <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#05050b"/><stop offset="0.6" stop-color="#0b0918"/><stop offset="1" stop-color="#130a22"/></linearGradient>
  <radialGradient id="haze" cx="0.25" cy="0.75" r="0.7"><stop offset="0" stop-color="#d63384" stop-opacity="0.16"/><stop offset="1" stop-color="#d63384" stop-opacity="0"/></radialGradient>
  <filter id="glow" x="-80%" y="-80%" width="260%" height="260%"><feGaussianBlur stdDeviation="9" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
  <filter id="soft" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="2.2"/></filter>
  <linearGradient id="title" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#ffffff"/><stop offset="0.55" stop-color="#ffd2ea"/><stop offset="1" stop-color="#ff8c42"/></linearGradient>
</defs>''')
o.append('<rect width="%d" height="%d" fill="url(#bg)"/><rect width="%d" height="%d" fill="url(#haze)"/>' % (W, H, W, H))

# ---- title ----
o.append('<text x="64" y="86" font-size="19" font-weight="600" letter-spacing="6" fill="#ff8c42">TINY TAPEOUT  ·  GF180MCU  ·  3 x 4 TILES</text>')
o.append('<text x="60" y="176" font-size="92" font-weight="700" fill="url(#title)" letter-spacing="-1">Tiny Voice</text>')
o.append('<text x="64" y="222" font-size="25" fill="#b9b4d6">A neural network that hears color words, in 53,000 bytes of weights.</text>')
# a smaller note: the memory game, with its four colors
for i, col in enumerate(("#ff4d5e", "#4da3ff", "#ffd84d", "#f4f6ff")):
    o.append('<circle cx="%d" cy="251" r="5" fill="%s" opacity="0.9"/>' % (70 + i * 17, col))
o.append('<text x="140" y="257" font-size="17" fill="#8f89b8">Also a memory game: it shows a sequence of colors, you say it back.</text>')

# ---- spectrogram: 16 bands x 102 frames (2 seconds), low bands at the bottom ----
X0, Y0, CW, CH, GAP = 64, 300, 6.6, 15.2, 1.4
n_fr = feat.shape[0]
glow, cells = [], []
for f in range(n_fr):
    for b in range(16):
        t = float(np.clip((feat[f, b] - lo) / (hi - lo), 0, 1)) ** 1.25
        x = X0 + f * CW
        y = Y0 + (15 - b) * CH
        r = '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="1.4" fill="%s"/>' % (x, y, CW - GAP, CH - GAP, ramp(t))
        cells.append(r)
        if t > 0.62:
            glow.append(r)
o.append('<g filter="url(#soft)" opacity="0.85">%s</g>' % "".join(glow))
o.append("<g>%s</g>" % "".join(cells))
SW = n_fr * CW
o.append('<text x="%d" y="%d" font-size="14" letter-spacing="3" fill="#7d78a3">WHAT THE CHIP HEARS  ·  16 BANDS  ·  50 FRAMES A SECOND</text>' % (X0, Y0 - 16))
for i, word in enumerate(("“red”", "“blue”", "“on”")):
    o.append('<text x="%.0f" y="%d" font-size="22" font-style="italic" fill="#e9e4ff" text-anchor="middle">%s</text>' % (X0 + SW * (i + 0.5) / 3, Y0 + 16 * CH + 30, word))

# ---- the network: five layers of 64 channels as 8 x 8 dots, activity from the reference model ----
layers = hw.load_layers(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "runs", "s64-multi", "weights.npz"))
ref = hw.Stream(layers)
acts = {}
for fr in feat:
    n0 = len(ref.log)
    ref.frame(fr)
    for it in ref.log[n0:]:
        if it[0] == "L" and it[1] < 5:
            acts[it[1]] = np.maximum(acts.get(it[1], 0), np.array(it[2]))
NX0, NY0, DOT, PITCH, LGAP = 772, 318, 3.1, 9.6, 82
for li in range(5):
    a = acts[li] / max(1, acts[li].max())
    x0 = NX0 + li * LGAP
    for k in range(64):
        cx = x0 + (k % 8) * PITCH
        cy = NY0 + (k // 8) * PITCH * 2.9
        t = float(a[k]) ** 0.7
        o.append('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="%s" opacity="%.2f"/>' % (cx, cy, DOT + 1.2 * t, ramp(0.25 + 0.75 * t), 0.35 + 0.65 * t))
    if li < 4:
        for k in range(0, 8):
            y = NY0 + k * PITCH * 2.9
            o.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#6f5aa8" stroke-width="0.7" opacity="0.35"/>' % (x0 + 7 * PITCH + 6, y, x0 + LGAP - 6, y))
o.append('<text x="%d" y="%d" font-size="14" letter-spacing="3" fill="#7d78a3">5 LAYERS  ·  64 CHANNELS  ·  8-BIT</text>' % (NX0, Y0 - 16))
# from the spectrogram into the network
o.append('<path d="M %.0f 421 C %.0f 421, %.0f 421, %d 421" stroke="#ff8c42" stroke-width="2" fill="none" opacity="0.8"/>' % (X0 + SW + 8, X0 + SW + 30, NX0 - 40, NX0 - 14))
o.append('<path d="M %d 415 l 10 6 l -10 6 z" fill="#ff8c42" opacity="0.9"/>' % (NX0 - 16))

# ---- the LEDs: blue is the one being said ----
LX, LY0, LSTEP = 1216, 322, 49.5
for i, (name, col) in enumerate(LEDS):
    cy = LY0 + i * LSTEP
    on = name == "blue"
    o.append('<line x1="%.0f" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-width="%s" opacity="%s"/>' % (NX0 + 4 * LGAP + 7 * PITCH + 10, NY0 + 3.5 * PITCH * 2.9, LX - 18, cy, col, "2" if on else "0.8", "0.9" if on else "0.25"))
    if on:
        o.append('<circle cx="%d" cy="%.1f" r="15" fill="%s" filter="url(#glow)"/>' % (LX, cy, col))
        o.append('<circle cx="%d" cy="%.1f" r="6" fill="#ffffff" opacity="0.9"/>' % (LX, cy))
    else:
        o.append('<circle cx="%d" cy="%.1f" r="13" fill="none" stroke="%s" stroke-width="2.2" opacity="0.55"/>' % (LX, cy, col))
        o.append('<circle cx="%d" cy="%.1f" r="5" fill="%s" opacity="0.35"/>' % (LX, cy, col))

# ---- footer ----
o.append('<line x1="64" y1="592" x2="1216" y2="592" stroke="#2a2444" stroke-width="1"/>')
o.append('<text x="64" y="620" font-size="15" letter-spacing="2.5" fill="#8f89b8">I2S MICROPHONE IN   ·   1 KB OF SRAM   ·   WEIGHTS IN FLASH   ·   WORD SET REPROGRAMMABLE</text>')
o.append('<text x="1216" y="620" font-size="15" letter-spacing="2" fill="#8f89b8" text-anchor="end">Ken Pettit</text>')
o.append("</svg>")
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "social-preview.svg")
open(out, "w").write("\n".join(o) + "\n")
print(out, len("\n".join(o)) // 1024, "KB;", n_fr, "frames; layer peaks", {k: int(v.max()) for k, v in acts.items()})
