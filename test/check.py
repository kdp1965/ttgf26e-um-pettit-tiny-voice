"""check.py WEIGHTS.npz [frames] [gain] [bank] [debug] [config] [extras]   Runs the RTL on a test clip and compares
every band level, layer output, score and LED state with the reference model.
Run from test/ with iverilog on the PATH.   check.py --random[=CLASSES] makes
random weights, a low threshold and a mix of LED actions.  gain (0..3, the
ui_in[3:2] setting) makes the microphone's words that much quieter, with
random bits below the ones the chip keeps, and a stretch loud enough to hit
the limit.  bank (0..3, ui_in[7:6]) puts the flash image in that 64 KB of
the flash.  debug (0 or 1, ui_in[5]) turns the serial debug stream on and
compares every byte of it too.  config (0..7) is the flash header's
configuration: 1 the I2C display (what it shows is compared), 2 the WS2812
pixels (compared too), 4 the debug stream on uo_out[3].  extras: 1 the
automatic gain (0.5 s release, so that it moves in a short run), 2 a
threshold per word, 4 a decision every 80 ms, 8 seven pixels (painted by
the words that have a color), 16 a tone per accepted word, 32 the
class number on uo_out[6:2], 64 another microphone timing (its word two
SCK periods later, in the right half, its bits taken at clock 12; the
testbench's microphone follows, with its data 9 clocks late), 128 a
program for every word (pixels, LEDs, tones, delays and loops; the pixels,
the LEDs and the tones are compared)."""
import os, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np
from tv import frontend, hw

here = os.path.dirname(os.path.abspath(__file__))
frames = int(sys.argv[2]) if len(sys.argv) > 2 else 50
gain = int(sys.argv[3]) if len(sys.argv) > 3 else 0
bank = int(sys.argv[4]) if len(sys.argv) > 4 else 0
debug = int(sys.argv[5]) if len(sys.argv) > 5 else 0
config = int(sys.argv[6]) if len(sys.argv) > 6 else 0
extras = int(sys.argv[7]) if len(sys.argv) > 7 else 0
agc = dict(release=250, gmax=6) if extras & 1 else None
thresholds = None
fast = bool(extras & 4)
seven = bool(extras & 8)
colours = None
actions = None
labels = None
bright, balance, palette = 32, (100, 100, 100), None
if sys.argv[1].startswith("--random"):
    ncls = int(sys.argv[1].split("=")[1]) if "=" in sys.argv[1] else 9
    rng = np.random.default_rng(3)
    spec = [(64, 16, 3, 1), (64, 64, 3, 2), (64, 64, 3, 1), (64, 64, 3, 2), (64, 64, 3, 2), (ncls, 64, 1, 1)]
    layers = [(rng.integers(-24, 25, (co, ci, k)).astype(np.int8), rng.integers(-3000, 3000, co).astype(np.int16), s, 1) for co, ci, k, s in spec]
    hw.set_threshold(2000)
    actions = [int(v) for v in rng.integers(0, 128, 16)]
    abc = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    bright, balance = 157, (100, 61, 33)
    palette = [tuple(int(v) for v in rng.integers(0, 4, 3)) for _ in range(5)]
    colours = [None if rng.random() < 0.3 else tuple(int(v) for v in rng.integers(0, 256, 3)) for _ in range(16)]
    if extras & 2:
        thresholds = [None if rng.random() < 0.3 else int(rng.integers(500, 6000)) for _ in range(16)]
    labels = ["".join(abc[int(v)] for v in rng.integers(0, len(abc), int(rng.integers(0, 9)))) for _ in range(16)]
else:
    layers = hw.load_layers(sys.argv[1])
    if extras & 2:
        thresholds = hw.COLOUR_THRESHOLDS_FAST if fast else hw.COLOUR_THRESHOLDS
programs = None
if extras & 128:
    # a program per class, of every kind of command; a tone is over before the next one starts
    rp = np.random.default_rng(11)
    programs = [None, None]
    for c in range(2, 16):
        cmds, quiet = [], 0
        for _ in range(int(rp.integers(3, 12))):
            kind = int(rp.integers(0, 6))
            if kind <= 1:
                cmds.append(("set", int(rp.integers(0, 8)), tuple(int(v) for v in rp.integers(0, 256, 3))))
            elif kind == 2:
                n = int(rp.integers(2, 6))
                cmds += [("delay", quiet + 1)] if quiet else []
                cmds.append(("tone", n, int(rp.integers(8, 60))))
                quiet = n
            elif kind == 3:
                cmds.append(("leds", int(rp.integers(0, 128))))
            else:
                n = int(rp.integers(0, 4))
                cmds.append(("delay", n))
                quiet = max(0, quiet - max(1, n))
        cmds += [("delay", quiet + 1)]
        if c % 3:
            cmds.append(("loop", [255, 1, 2][c % 4 % 3]))
        programs.append(cmds)
    programs[5] = [("set", 7, (1, 2, 3))] * 20 + [("set", 0, (9, 9, 9))]      # more than a frame's 16 commands
    if sys.argv[1].startswith("--random"):
        # (with the random weights class 2 is the word that stays: a busy program for it)
        busy = []
        for i in range(7):
            busy += [("set", i, (40 * i + 5, 255 - 30 * i, 17 * i)), ("leds", (hw.TOGGLE << 5) | (1 << (i % 5))), ("tone", 2, 20 + 9 * i), ("delay", 3)]
        programs[2] = busy + [("set", 7, (0, 0, 0)), ("leds", (hw.SHOW << 5) | 0x15), ("delay", 2), ("loop", 255)]
open(os.path.join(here, "..", "src", "net_params.vh"), "w").write(hw.params_vh(layers))
image = hw.flash_image(layers, actions=actions, labels=labels, config=config, brightness=bright, balance=balance, palette=palette, thresholds=thresholds, agc=agc, fast=fast, seven=seven, colours=colours, beep=bool(extras & 16), class_view=bool(extras & 32),
    mic=dict(phase=12, start=3, right=True) if extras & 64 else None, programs=programs)
open(os.path.join(here, "flash.hex"), "w").write("\n".join("%02x" % v for v in image) + "\n")

# the clip: speech from the test set, several clips one after the other, loud
d = np.load(os.path.join(here, "..", "data", "cache", "audio_test.npz"))
pick = [int(np.flatnonzero(d["label"] == c)[3]) for c in (2, 8, 4, 7, 5, 3, 6)]
audio = np.concatenate([d["audio"][i].astype(np.int64) * 4 for i in pick]).clip(-32768, 32767)
ns = frames * 320 - 1
# the microphone's 24-bit words: the speech at 1 / gain of its level, random
# bits below what the chip keeps, and half a second three times too loud
rng2 = np.random.default_rng(9)
loud = audio[:ns].copy()
loud[4000:12000] *= 3
keep = 8 - 2 * gain
w = np.clip(loud * 256 >> (2 * gain), -(1 << 23), (1 << 23) - 1)
w = (w >> keep << keep) | rng2.integers(0, 1 << keep, ns)
x = frontend.mic_sample(w, gain)
xc = [0] + [int(v) for v in x]            # what the chip takes: it sees one zero sample first
if agc:
    # The gain is automatic from the second frame after the first decision
    # (the header is read at the decision; the front end takes the setting
    # at the next frame's end).  The first decision's frame follows from
    # the strides alone.
    dry = hw.Stream(layers)
    f0 = 0
    while not any(it[0] == "S" for it in dry.log):
        dry.frame([0] * 16)
        f0 += 1
    s0 = (f0 + 1) * 320
    xa, gains = frontend.agc_samples(np.array([0] + [int(v) for v in w])[s0:], **agc)
    xc = xc[:s0] + [int(v) for v in xa]
    print("automatic gain from sample %d; its gain went through %s" % (s0, sorted(set(int(v) for v in gains[0]))))
open(os.path.join(here, "samples.hex"), "w").write("\n".join("%06x" % (int(v) & 0xFFFFFF) for v in w) + "\n")

# the reference: the chip sees one zero sample first
feats = frontend.features_ref(xc)
ref = hw.Stream(layers, actions=actions, thresholds=thresholds, fast=fast, colours=hw.word_colours(colours, bright, balance), image=image)
exp = []
uart = [0xF2, 0, 0, 0, 0, 0, 0]      # the debug stream: the RAM test's result (nothing wrong), then a
                                     # packet per frame, and one per decision
disp = hw.Display(labels)
dexp, pexp = [], []      # what the display shows and what the pixels are sent, when they change
nprog = 0
on_from = None           # the first frame with the configuration read from the flash
for f, fr in enumerate(feats):
    # the frame's start: the display moves on and, every fourth frame, is
    # sent; the pixels are sent every frame
    disp.tick()
    ref.tick()
    if on_from is not None:
        if (f - on_from) % 4 == 3:
            line = "".join("%04x" % p for p in disp.window())
            if not dexp or dexp[-1] != line:
                dexp.append(line)
        line = "".join("%02x" % b for b in (hw.painted_frame(ref.px) if seven else hw.pixel_frame(ref.leds, hw.pixel_levels(bright, balance), palette)))
        if not pexp or pexp[-1] != line:
            pexp.append(line)
    exp += ["F %d %d" % (k, v) for k, v in enumerate(fr)]
    uart += [0xF0] + [int(v) for v in fr]
    n0 = len(ref.log)
    ref.frame(fr)
    nprog += ref.prun and ref.pwait == 0 and ref.pc == ref.pstart and ref.ploop == 0
    for item in ref.log[n0:]:
        if item[0] == "L":
            exp += ["L %d %d %d" % (item[1], o, v) for o, v in enumerate(item[2])]
        else:
            if on_from is None:
                on_from = f + 1
            if item[2]:
                disp.load(item[2])
            exp += ["S " + " ".join(str(v) for v in item[1]), "D %d %d" % (item[3], item[4])]
            uart += [0xF1, len(item[1])]
            for v in item[1]:
                uart += [v & 255, (v >> 8) & 255, (v >> 16) & 255]
            uart += [item[4], item[3]]

gl = os.environ.get("GATES") == "yes"
src = ["../src/tt_um_pettit_tiny_voice.v", "../src/tv_frontend.v", "../src/tv_flash.v", "../src/tv_engine.v", "../src/tv_ram.v", "../src/tv_game.v", "../src/tv_debug.v", "../src/tv_display.v", "../src/tv_pixels.v", "../src/tv_bist.v", "../src/tv_ramtest.v", "../src/tv_beep.v"]
cmd = ["iverilog", "-g2012", "-o", "sim.vvp", "-I", "../src", "-DTV_BEHAVIORAL_RAM", "-Ptb.NS=%d" % ns] + src + ["tb.v"]
subprocess.check_call(cmd, cwd=here)
simout = subprocess.run(["vvp", "-n", "sim.vvp", "+gain=%d" % gain, "+bank=%d" % bank, "+debug=%d" % debug, "+cfg=%d" % config, "+micdly=%d" % (9 if extras & 64 else 0)], cwd=here, capture_output=True, text=True).stdout
print("".join(l + "\n" for l in simout.split("\n") if "front end" in l or "engine" in l or "microphone timing" in l or "ERROR" in l), end="")
got = open(os.path.join(here, "trace.txt")).read().split("\n")[:-1]
kinds = {k: sum(1 for l in exp if l[0] == k) for k in "FLSD"}
bad = next((i for i, (a, b) in enumerate(zip(got, exp)) if a != b), None)
if bad is None and len(got) == len(exp) and os.environ.get("SAVE_CI"):
    ci = os.path.join(here, "ci")
    for name in ("samples.hex", "flash.hex"):
        open(os.path.join(ci, name), "w").write(open(os.path.join(here, name)).read())
    open(os.path.join(ci, "expected.txt"), "w").write("\n".join(exp) + "\n")
    open(os.path.join(ci, "ns.txt"), "w").write("%d\n" % ns)
    open(os.path.join(ci, "gain.txt"), "w").write("%d\n" % gain)
    open(os.path.join(ci, "plus.txt"), "w").write("+gain=%d +bank=%d +debug=%d +cfg=%d\n" % (gain, bank, debug, config))
    open(os.path.join(ci, "disp.txt"), "w").write("".join(l + "\n" for l in (dexp if config & 1 else [])))
    open(os.path.join(ci, "pix.txt"), "w").write("".join(l + "\n" for l in (pexp if config & 2 else [])))
    open(os.path.join(ci, "uart.txt"), "w").write("".join("%02x\n" % v for v in ((uart[7 + 17 * on_from:] if config & 4 else uart) if debug else [])))
ugot = [int(l, 16) for l in open(os.path.join(here, "uart.txt")).read().split()]
uexp = uart if debug else []
if config & 4 and on_from is not None:
    # until the configuration has been read the stream is on uo_out[7]: the
    # frames before that are not on the pin the testbench reads
    uexp = uexp[7 + 17 * on_from:]
# the stream of the last frame may still be going out when the simulation ends
ubad = next((i for i, (a, b) in enumerate(zip(ugot, uexp)) if a != b), None)
if ubad is not None or len(ugot) < len(uexp) - 60 or len(ugot) > len(uexp):
    print("DEBUG STREAM DIFFERENT: %d bytes from the RTL, %d expected, first difference at byte %s" % (len(ugot), len(uexp), ubad))
    sys.exit(1)
if debug:
    print("debug stream: %d bytes the same (%d expected in all)" % (len(ugot), len(uexp)))
# the display and the pixels: the last change may come after the last frame
for name, want, on in (("disp.txt", dexp, config & 1), ("pix.txt", pexp, config & 2)):
    have = open(os.path.join(here, name)).read().split("\n")[:-1]
    want = want if on else []
    if have[:len(want)] != want or len(have) > len(want) + 1 or any("ERROR" in l for l in have):
        print("%s DIFFERENT: from the RTL %s, expected %s" % (name, have[:12], want[:12]))
        sys.exit(1)
    if on:
        print("%s: %d changes the same" % ("display" if name[0] == "d" else "pixels", len(want)))
if programs is not None:
    # the tones: for each, the half period and about how many of them there were
    F = 327680
    tgot = [tuple(int(v) for v in l.split()) for l in open(os.path.join(here, "tone.txt")).read().split("\n")[:-1]]
    twant = []
    for half, f0, n, cutf, mid in ref.tones:
        lo, hi = (n * F - 2000, n * F) if cutf is None else ((cutf - f0) * F, (cutf - f0 + 1) * F)
        if mid:      # a word's tone starts somewhere in its frame
            lo -= F
        twant.append((half, lo // half - 2, hi // half))
    ok = len(tgot) == len(twant) and all(g[0] == w_[0] and w_[1] <= g[1] <= w_[2] for g, w_ in zip(tgot, twant))
    if not ok:
        print("TONES DIFFERENT: from the RTL %s, expected (half period, fewest, most) %s" % (tgot[:10], twant[:10]))
        sys.exit(1)
    print("tones: %d the same (half period and length); %d programs started" % (len(twant), nprog))
if bad is None and len(got) == len(exp):
    print("the same: %d lines (%d band levels, %d layer outputs, %d score updates) over %d frames; gain setting %d, bank %d, %d samples at the limit" % (
        len(exp), kinds["F"], kinds["L"], kinds["S"], len(feats), gain, bank, int((np.abs(np.array(xc)) >= 32767).sum())))
    print("LEDs and last class over time:", " ".join(l[2:].replace(" ", "/") for l in exp if l[0] == "D"))
else:
    print("DIFFERENT: %d lines from the RTL, %d expected; first difference at line %s" % (len(got), len(exp), bad))
    if bad is not None:
        for i in range(max(0, bad - 2), min(len(exp), bad + 3)):
            print("  %6d  rtl %-30s ref %s" % (i, got[i] if i < len(got) else "-", exp[i]))
    sys.exit(1)
