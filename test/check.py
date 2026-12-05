"""check.py WEIGHTS.npz [frames] [gain] [bank] [debug]   Runs the RTL on a test clip and compares
every band level, layer output, score and LED state with the reference model.
Run from test/ with iverilog on the PATH.   check.py --random[=CLASSES] makes
random weights, a low threshold and a mix of LED actions.  gain (0..3, the
ui_in[3:2] setting) makes the microphone's words that much quieter, with
random bits below the ones the chip keeps, and a stretch loud enough to hit
the limit.  bank (0..3, ui_in[7:6]) puts the flash image in that 64 KB of
the flash.  debug (0 or 1, ui_in[5]) turns the serial debug stream on and
compares every byte of it too."""
import os, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np
from tv import frontend, hw

here = os.path.dirname(os.path.abspath(__file__))
frames = int(sys.argv[2]) if len(sys.argv) > 2 else 50
gain = int(sys.argv[3]) if len(sys.argv) > 3 else 0
bank = int(sys.argv[4]) if len(sys.argv) > 4 else 0
debug = int(sys.argv[5]) if len(sys.argv) > 5 else 0
actions = None
if sys.argv[1].startswith("--random"):
    ncls = int(sys.argv[1].split("=")[1]) if "=" in sys.argv[1] else 9
    rng = np.random.default_rng(3)
    spec = [(64, 16, 3, 1), (64, 64, 3, 2), (64, 64, 3, 1), (64, 64, 3, 2), (64, 64, 3, 2), (ncls, 64, 1, 1)]
    layers = [(rng.integers(-24, 25, (co, ci, k)).astype(np.int8), rng.integers(-3000, 3000, co).astype(np.int16), s, 1) for co, ci, k, s in spec]
    hw.set_threshold(2000)
    actions = [int(v) for v in rng.integers(0, 128, 16)]
else:
    layers = hw.load_layers(sys.argv[1])
open(os.path.join(here, "..", "src", "net_params.vh"), "w").write(hw.params_vh(layers))
open(os.path.join(here, "flash.hex"), "w").write("\n".join("%02x" % v for v in hw.flash_image(layers, actions=actions)) + "\n")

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
open(os.path.join(here, "samples.hex"), "w").write("\n".join("%06x" % (int(v) & 0xFFFFFF) for v in w) + "\n")

# the reference: the chip sees one zero sample first
feats = frontend.features_ref([0] + [int(v) for v in x])
ref = hw.Stream(layers, actions=actions)
exp = []
uart = []                # the debug stream: a packet per frame, and one per decision
for fr in feats:
    exp += ["F %d %d" % (k, v) for k, v in enumerate(fr)]
    uart += [0xF0] + [int(v) for v in fr]
    n0 = len(ref.log)
    ref.frame(fr)
    for item in ref.log[n0:]:
        if item[0] == "L":
            exp += ["L %d %d %d" % (item[1], o, v) for o, v in enumerate(item[2])]
        else:
            exp += ["S " + " ".join(str(v) for v in item[1]), "D %d %d" % (item[3], item[4])]
            uart += [0xF1, len(item[1])]
            for v in item[1]:
                uart += [v & 255, (v >> 8) & 255, (v >> 16) & 255]
            uart += [item[4], item[3]]

gl = os.environ.get("GATES") == "yes"
src = ["../src/tt_um_pettit_tiny_voice.v", "../src/tv_frontend.v", "../src/tv_flash.v", "../src/tv_engine.v", "../src/tv_ram.v", "../src/tv_game.v", "../src/tv_debug.v"]
cmd = ["iverilog", "-g2012", "-o", "sim.vvp", "-I", "../src", "-DTV_BEHAVIORAL_RAM", "-Ptb.NS=%d" % ns] + src + ["tb.v"]
subprocess.check_call(cmd, cwd=here)
simout = subprocess.run(["vvp", "-n", "sim.vvp", "+gain=%d" % gain, "+bank=%d" % bank, "+debug=%d" % debug], cwd=here, capture_output=True, text=True).stdout
print("".join(l + "\n" for l in simout.split("\n") if "front end" in l), end="")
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
    open(os.path.join(ci, "plus.txt"), "w").write("+gain=%d +bank=%d +debug=%d\n" % (gain, bank, debug))
    open(os.path.join(ci, "uart.txt"), "w").write("".join("%02x\n" % v for v in (uart if debug else [])))
ugot = [int(l, 16) for l in open(os.path.join(here, "uart.txt")).read().split()]
uexp = uart if debug else []
# the stream of the last frame may still be going out when the simulation ends
ubad = next((i for i, (a, b) in enumerate(zip(ugot, uexp)) if a != b), None)
if ubad is not None or len(ugot) < len(uexp) - 60 or len(ugot) > len(uexp):
    print("DEBUG STREAM DIFFERENT: %d bytes from the RTL, %d expected, first difference at byte %s" % (len(ugot), len(uexp), ubad))
    sys.exit(1)
if debug:
    print("debug stream: %d bytes the same (%d expected in all)" % (len(ugot), len(uexp)))
if bad is None and len(got) == len(exp):
    print("the same: %d lines (%d band levels, %d layer outputs, %d score updates) over %d frames; gain setting %d, bank %d, %d samples at the limit" % (
        len(exp), kinds["F"], kinds["L"], kinds["S"], len(feats), gain, bank, int((np.abs(x) >= 32767).sum())))
    print("LEDs and last class over time:", " ".join(l[2:].replace(" ", "/") for l in exp if l[0] == "D"))
else:
    print("DIFFERENT: %d lines from the RTL, %d expected; first difference at line %s" % (len(got), len(exp), bad))
    if bad is not None:
        for i in range(max(0, bad - 2), min(len(exp), bad + 3)):
            print("  %6d  rtl %-30s ref %s" % (i, got[i] if i < len(got) else "-", exp[i]))
    sys.exit(1)
