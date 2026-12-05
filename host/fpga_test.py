#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""fpga_test.py [WEIGHTS.npz] [--port=/dev/cu.usbmodem...] [--gap=1.2] [--seed=5] [--gain=0] [--noflash]

Tiny Voice on the Tiny Tapeout FPGA breakout, with no microphone: the board's
RP2350 programs the QSPI PMOD's flash with the weights and then plays test-set
speech into ui_in[0] as an I2S microphone would.  The words the FPGA accepts
are compared with the ones the reference model (tv/hw.py) accepts for the same
samples.  With --gain=N (1..3) the speech is sent 4, 16 or 64 times quieter
and the design's gain pins are set to make up for it.  Needs the bitstream (make -C fpga), mpremote, and the datasets."""
import os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, ".."))
import numpy as np
from tv import frontend, hw, data

args = [a for a in sys.argv[1:] if not a.startswith("--")]
opt = dict((a[2:].split("=") + ["1"])[:2] for a in sys.argv[1:] if a.startswith("--"))
weights = args[0] if args else os.path.join(here, "..", "runs", "s64-multi", "weights.npz")
port = opt.get("port") or sorted(p for p in os.listdir("/dev") if p.startswith("cu.usbmodem"))[0]
port = port if port.startswith("/") else "/dev/" + port
gap, seed, gain = float(opt.get("gap", 1.2)), int(opt.get("seed", 5)), int(opt.get("gain", 0))
build = os.path.join(here, "build")
os.makedirs(build, exist_ok=True)

# ---- the flash image and the speech ----
layers = hw.load_layers(weights)
open(os.path.join(build, "flash.bin"), "wb").write(hw.flash_image(layers))
d = np.load(os.path.join(data.CACHE, "audio_test.npz"))
rng = np.random.default_rng(seed)
order = rng.permutation(np.arange(2, 9))
g = int(gap * 16000)
audio = rng.standard_normal(g * 7 + 24000) * 20
for i, c in enumerate(order):
    clip = d["audio"][rng.choice(np.flatnonzero(d["label"] == c))].astype(np.float64)
    audio[i * g:i * g + 16000] += clip * (8000.0 / max(1.0, np.abs(clip).max()))
# the 16 bits sent are the top of the microphone's 24-bit word
w16 = np.clip(np.round(audio), -32768, 32767).astype(np.int64) >> (2 * gain)
x = frontend.mic_sample(w16 << 8, gain)
u = (w16 & 0xFFFF).astype(np.uint16)
rev = np.zeros_like(u)
for b in range(16):
    rev |= ((u >> b) & 1) << (15 - b)
rev.astype("<u2").tofile(os.path.join(build, "audio.bin"))

# ---- what the reference model accepts: the chip sees one zero sample first ----
feats = frontend.features(np.concatenate([[0], x])[None, :])[0]
ref = hw.Stream(layers)
expect = []
for f, fr in enumerate(feats):
    n0 = len(ref.log)
    ref.frame(fr)
    expect += [((f + 1) * 20, it[2]) for it in ref.log[n0:] if it[0] == "S" and it[2]]
print("gain setting %d: the words are sent with peaks near %.0f dBFS" % (gain, 20 * np.log10(8000 / 32768.0) - 12.04 * gain))
print("spoken:   ", " ".join(data.CLASSES[c] for c in order), "(one every %.1f s)" % gap)
print("reference:", " ".join("%s@%.2fs" % (data.CLASSES[c], t / 1000) for t, c in expect))

# ---- the board ----
def mp(*a, **k):
    return subprocess.run(["mpremote", "connect", port] + list(a), capture_output=True, text=True, **k)
mp("mkdir", ":/tv")
for src, dst in ((os.path.join(here, "..", "fpga", "build", "tt_um_pettit_tiny_voice.bin"), ":/bitstreams/tt_um_pettit_tiny_voice.bin"),
                 (os.path.join(build, "flash.bin"), ":/tv/flash.bin"), (os.path.join(build, "audio.bin"), ":/tv/audio.bin")):
    r = mp("cp", src, dst)
    if r.returncode:
        sys.exit("copy failed: " + r.stderr[-300:])
script = open(os.path.join(here, "board_test.py")).read()
if "noflash" in opt:
    script = script.replace("DO_FLASH = True", "DO_FLASH = False")
script = script.replace("GAIN = 0 ", "GAIN = %d " % gain)
open(os.path.join(build, "board_run.py"), "w").write(script)
r = mp("run", os.path.join(build, "board_run.py"), timeout=180)
out = r.stdout + r.stderr
for line in out.split("\n"):
    if line.startswith(("flash", "status", "clock")) or "Error" in line or "Traceback" in line or line.startswith("  File"):
        print(line)
got = [(int(l.split()[1]), int(l.split()[2])) for l in out.split("\n") if l.startswith("E ")]
print("FPGA:     ", " ".join("%s@%.2fs" % (data.CLASSES[c] if c < len(data.CLASSES) else c, t / 1000) for t, c in got))
if "DONE" not in out:
    print(out[-1500:])
    sys.exit("the board script did not finish")
same = [c for _, c in got] == [c for _, c in expect]
late = max([abs(a[0] - b[0]) for a, b in zip(got, expect)] or [0])
print("SAME words in the same order as the reference (%d), largest time difference %d ms" % (len(got), late) if same else "DIFFERENT from the reference")
sys.exit(0 if same else 1)
