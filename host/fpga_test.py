#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""fpga_test.py [WEIGHTS.npz] [--port=/dev/cu.usbmodem...] [--gap=1.2] [--seed=5] [--gain=0] [--bank=0] [--thr=N] [--debug] [--cfg=N] [--bright=32] [--balance=R,G,B] [--agc[=RELEASE]] [--perword] [--thresholds=FILE.json] [--fast] [--seven] [--beep] [--programs] [--leds] [--noflash]

Tiny Voice on the Tiny Tapeout FPGA breakout, with no microphone: the board's
RP2350 programs the QSPI PMOD's flash with the weights and then plays test-set
speech into ui_in[0] as an I2S microphone would.  The words the FPGA accepts
are compared with the ones the reference model (tv/hw.py) accepts for the same
samples.  With --gain=N (1..3) the speech is sent 4, 16 or 64 times quieter
and the design's gain pins are set to make up for it.  --bank=N puts the
image in the Nth 64 KB of the flash and selects it with ui_in[7:6]; --thr=N
gives that image another threshold (so two banks can be told apart).
--debug turns the debug stream on (ui_in[5]), captures it from uo_out[7] and
compares every byte with the stream the reference model would send.
--cfg=N sets the flash header's configuration: 1 the I2C display (the board
records the two lines and what the display would show is compared), 2 the
WS2812 pixels (recorded and compared too; --bright and --balance, three
percentages, set their levels), 4 the debug stream on uo_out[3].
--agc turns the automatic gain on (RELEASE: blocks of 2 ms of quiet before a
step up: 1000, 500, 2000 or 250); --perword gives the words the thresholds
of their own in tv/hw.py; --fast asks for a decision every 80 ms; --seven for seven
pixels, painted by the color words as they are said; --programs gives some
of the words the programs of hw.demo_programs (pixels and tones: use it with
--seven --cfg=2).  The image shows the
class number on uo_out[6:2] (that is how this test sees the accepted words)
unless the pixels or the stream use those pins, or --leds asks for the LEDs.  Needs the bitstream (make -C fpga), mpremote, and the datasets."""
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
bank, debug = int(opt.get("bank", 0)), int("debug" in opt)
thr = int(opt["thr"]) if "thr" in opt else None
cfg, bright = int(opt.get("cfg", 0)), int(opt.get("bright", 32))
balance = tuple(int(v) for v in opt.get("balance", "100,100,100").split(","))
agc = dict(release=int(opt["agc"]) if opt["agc"] != "1" else 1000, gmax=6) if "agc" in opt else None
fast = "fast" in opt
seven = "seven" in opt
thresholds = (hw.COLOUR_THRESHOLDS_FAST if fast else hw.COLOUR_THRESHOLDS) if "perword" in opt else None
if "thresholds" in opt:                  # a list from tools/tune_thresholds.py
    import json
    thresholds = json.load(open(opt["thresholds"]))
programs = hw.demo_programs(bright) if "programs" in opt else None
build = os.path.join(here, "build")
os.makedirs(build, exist_ok=True)

# ---- the flash image and the speech ----
layers = hw.load_layers(weights)
image = hw.flash_image(layers, thr, config=cfg, brightness=bright, balance=balance, thresholds=thresholds, agc=agc, fast=fast, seven=seven, beep="beep" in opt,
                       class_view=not cfg & 6 and "leds" not in opt, programs=programs)
open(os.path.join(build, "flash.bin"), "wb").write(image)      # the class number on the pins, to see which words are accepted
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
xc = np.concatenate([[0], x])
if agc:
    # automatic from the second frame after the first decision (see test/check.py)
    dry, f0 = hw.Stream(layers), 0
    while not any(it[0] == "S" for it in dry.log):
        dry.frame([0] * 16)
        f0 += 1
    s0 = (f0 + 1) * 320
    xa, gains = frontend.agc_samples(np.concatenate([[0], w16 << 8])[s0:], **agc)
    xc = np.concatenate([xc[:s0], xa])
    print("automatic gain: it went through", sorted(set(int(v) for v in gains[0])), "(powers of two)")
feats = frontend.features(xc[None, :])[0]
ref = hw.Stream(layers, thr, thresholds=thresholds, fast=fast, colours=hw.word_colours(None, bright, balance), image=image)
expect = []
uart = [0xF2, 0, 0, 0, 0, 0, 0]      # the debug stream: the RAM test's result (nothing wrong), then a
                                     # packet per frame, and one per decision
disp = hw.Display()
dexp, pexp = [], []      # what the display shows and what the pixels are sent, when they change
on_from = None           # the first frame with the configuration read from the flash
for f, fr in enumerate(feats):
    disp.tick()
    ref.tick()
    if on_from is not None:
        if (f - on_from) % 4 == 3:
            line = "".join("%04x" % p for p in disp.window())
            if not dexp or dexp[-1] != line:
                dexp.append(line)
        line = "".join("%02x" % b for b in (hw.painted_frame(ref.px) if seven else hw.pixel_frame(ref.leds, hw.pixel_levels(bright, balance))))
        if not pexp or pexp[-1] != line:
            pexp.append(line)
    uart += [0xF0] + [int(v) for v in fr]
    n0 = len(ref.log)
    ref.frame(fr)
    for it in ref.log[n0:]:
        if it[0] != "S":
            continue
        if on_from is None:
            on_from = f + 1
        if it[2]:
            disp.load(it[2])
        if it[2]:
            expect.append(((f + 1) * 20, it[2]))
        uart += [0xF1, len(it[1])]
        for v in it[1]:
            uart += [v & 255, (v >> 8) & 255, (v >> 16) & 255]
        uart += [it[4], it[3]]
print("bank %d, threshold %d%s" % (bank, ref.threshold, ", debug stream on" if debug else ""))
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
script = script.replace("GAIN = 0 ", "GAIN = %d " % gain).replace("BANK = 0 ", "BANK = %d " % bank).replace("DEBUG = 0 ", "DEBUG = %d " % debug).replace("CFG = 0 ", "CFG = %d " % cfg)
open(os.path.join(build, "board_run.py"), "w").write(script)
r = mp("run", os.path.join(build, "board_run.py"), timeout=180)
out = r.stdout + r.stderr
for line in out.split("\n"):
    if line.startswith(("flash", "status", "clock")) or "Error" in line or "Traceback" in line or line.startswith("  File"):
        print(line)
got = [(int(l.split()[1]), int(l.split()[2])) for l in out.split("\n") if l.startswith("E ")]
if not cfg & 6:        # (otherwise the class number's pins carry the pixels' data or the stream)
    print("FPGA:     ", " ".join("%s@%.2fs" % (data.CLASSES[c] if c < len(data.CLASSES) else c, t / 1000) for t, c in got))
if "DONE" not in out:
    print(out[-1500:])
    sys.exit("the board script did not finish")
fail = False
if cfg & 1:
    # SDA at every rise of SCL: per transaction the address and a second
    # byte (9 bits each, the ninth the acknowledge, which nothing drives),
    # eight more bytes if the second was 00h, and one more rise for the stop
    raw = bytes.fromhex("".join(l[2:] for l in out.split("\n") if l.startswith("I ")))
    words = [int.from_bytes(raw[i:i + 4], "little") for i in range(0, len(raw), 4)]
    bits = [(w >> (31 - 2 * k)) & 1 for w in words for k in range(16)]
    dgot, i, bad, ntx = [], 0, 0, 0
    def byte():
        global i
        v = int("".join(str(b) for b in bits[i:i + 8]), 2)
        ack = bits[i + 8]
        i += 9
        return v, ack
    while i + 19 <= len(bits):
        a, k1 = byte()
        c, k2 = byte()
        data = []
        if c == 0x00:
            if i + 73 > len(bits):
                break
            data = [byte()[0] for _ in range(8)]
        stop = bits[i]
        i += 1
        ntx += 1
        if a != 0xE0 or stop != 0 or (c != 0 and c not in (0x21, 0x81, 0xEF)):
            bad += 1
            continue
        if data:
            line = "".join("%02x%02x" % (data[2 * j + 1], data[2 * j]) for j in range(4))
            if not dgot or dgot[-1] != line:
                dgot.append(line)
    back = dict((v, k) for k, v in hw.FONT14.items())
    text = lambda line: "".join(back.get(int(line[j:j + 4], 16), "?") for j in range(0, 16, 4))
    ok = bad == 0 and dgot[:len(dexp)] == dexp and len(dgot) <= len(dexp) + 2
    print("display: %d I2C transactions, %d malformed; shown: %s" % (ntx, bad, " | ".join(text(l) for l in dgot)))
    print("         %s" % ("THE SAME as the reference (%d changes)" % len(dexp) if ok else "DIFFERENT; expected: " + " | ".join(text(l) for l in dexp)))
    fail |= not ok
if cfg & 2:
    raw = bytes.fromhex("".join(l[2:] for l in out.split("\n") if l.startswith("X ")))
    words = [int.from_bytes(raw[i:i + 4], "little") & 0xFFFFFF for i in range(0, len(raw), 4)]
    pgot = []
    npx = 7 if seven else 5
    for i in range(0, len(words) - npx + 1, npx):
        line = "".join("%06x" % w for w in words[i:i + npx])
        if not pgot or pgot[-1] != line:
            pgot.append(line)
    ok = pgot[:len(pexp)] == pexp and len(pgot) <= len(pexp) + 2
    print("pixels:  %d frames of %d pixels; %s" % (len(words) // npx, npx, "THE SAME as the reference (%d changes)" % len(pexp) if ok else "DIFFERENT"))
    if not ok:
        print("  got     ", pgot[:8], "\n  expected", pexp[:8])
    else:
        print("         green-red-blue per pixel, as they change: " + " ".join(pexp[:6]))
    fail |= not ok
if cfg & 4 and on_from is not None:
    uart = uart[7 + 17 * on_from:]   # before the configuration is read the stream is on uo_out[7]
if debug:
    ugot = list(bytes.fromhex("".join(l[2:] for l in out.split("\n") if l.startswith("U "))))
    n = min(len(ugot), len(uart))
    bad = [i for i in range(n) if ugot[i] != uart[i]]
    print("debug stream: %d bytes captured, %d expected for the speech sent; %s" % (
        len(ugot), len(uart), "the first %d are THE SAME" % n if not bad else "first difference at byte %d (%d differ)" % (bad[0], len(bad))))
    if bad:
        a = max(0, bad[0] - 20)
        print("  got     ", " ".join("%02x" % v for v in ugot[a:a + 60]))
        print("  expected", " ".join("%02x" % v for v in uart[a:a + 60]))
    sys.exit(0 if not bad and n >= len(uart) - 40 and not fail else 1)
if cfg & 6:
    # the class number's pins carry the pixels' data or the stream
    sys.exit(1 if fail else 0)
same = [c for _, c in got] == [c for _, c in expect]
late = max([abs(a[0] - b[0]) for a, b in zip(got, expect)] or [0])
print("SAME words in the same order as the reference (%d), largest time difference %d ms" % (len(got), late) if same else "DIFFERENT from the reference")
sys.exit(0 if same else 1)
