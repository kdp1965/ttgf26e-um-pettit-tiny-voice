"""The network as the chip runs it: one column of band levels at a time, with
three columns of history per layer in a 1 KB RAM and the weights streamed
from flash.  This file fixes the RAM layout and the flash image, writes the
parameter file the RTL includes, and has the streaming reference model the
RTL is checked against.

    python -m tv.hw runs/s64/weights.npz    -> src/net_params.vh, test/flash.hex

RAM: for every layer a buffer of K columns of its input (K = kernel size),
used as a ring: `wp` is the slot the next column is written to, which is
also the oldest column once it has been advanced.

Flash: a 32-byte header, then per layer, per output o: bias (2 bytes, low
first), then for each kernel tap (oldest column first) the weights of every
input channel.  The header is what makes one chip serve any word set:

    0..2    the threshold, low byte first: a word is accepted when its score
            beats silence (class 0) and unknown (class 1) by more than this
    3       the number of classes - 1 (classes 2 and up are words; 16 at most)
    4..15   0
    16..31  per class, what accepting it does to the five LEDs: bits 4..0 are
            a mask, bits 6..5 say what to do with it: 0 turn those on, 1 turn
            those off, 2 show exactly those, 3 toggle those

Scores: s[c] = s[c] - (s[c] >> 2) + score[c] every time the last layer runs
(a leaky sum over about the last four columns), instead of the plain sum over
a one second clip that training uses.
"""
import sys, os
import numpy as np
from . import frontend

SHIFT = 6
HEADER = 32
MAX_CLASSES = 16
ON, OFF, SHOW, TOGGLE = 0, 1, 2, 3
# the colour words: silence, unknown, red, green, blue, yellow, white, on, off
COLOUR_ACTIONS = [0, 0] + [(ON << 5) | (1 << i) for i in range(5)] + [(SHOW << 5) | 0x1F, (SHOW << 5) | 0x00]
THRESHOLD = 4096          # a keyword must beat silence and unknown by this much (in score units);
                          # load_layers replaces it with the one saved with the weights


def set_threshold(v):
    global THRESHOLD
    THRESHOLD = int(v)


def load_layers(path):
    w = np.load(path)
    if "threshold" in w.files:
        set_threshold(w["threshold"])
    n = len(w["stride"])
    return [(w["w%d" % i], w["b%d" % i], int(w["stride"][i]), int(w["dilation"][i])) for i in range(n)]


def layout(layers):
    """Per layer: dict(cin, cout, k, stride, ibase, fbase); and the totals."""
    out, ram, flash = [], 0, HEADER
    for (w, b, s, d) in layers:
        co, ci, k = w.shape
        assert d == 1, "the RTL has no dilation"
        out.append(dict(cin=ci, cout=co, k=k, stride=s, ibase=ram, fbase=flash))
        ram += k * ci
        flash += co * (2 + k * ci)
    return out, ram, flash


def flash_image(layers, threshold=None, actions=None):
    ncls = layers[-1][0].shape[0]
    assert 3 <= ncls <= MAX_CLASSES
    actions = list(COLOUR_ACTIONS if actions is None else actions)
    actions = (actions + [0] * MAX_CLASSES)[:MAX_CLASSES]
    thr = THRESHOLD if threshold is None else int(threshold)
    img = bytearray(thr.to_bytes(3, "little") + bytes([ncls - 1]) + bytes(12) + bytes(actions))
    assert len(img) == HEADER
    for (w, b, s, d) in layers:
        co, ci, k = w.shape
        for o in range(co):
            img += int(b[o]).to_bytes(2, "little", signed=True)
            for j in range(k):
                img += bytes(int(v) & 0xFF for v in w[o, :, j])
    return bytes(img)


def params_vh(layers):
    lay, ram, flash = layout(layers)
    nl = len(lay)
    def fn(name, width, key, f=lambda v: v):
        s = "function [%d:0] %s(input [2:0] l);\n  case (l)\n" % (width - 1, name)
        for i, L in enumerate(lay):
            s += "    3'd%d: %s = %d'd%d;\n" % (i, name, width, f(L[key]))
        return s + "    default: %s = %d'd0;\n  endcase\nendfunction\n" % (name, width)
    t = "// Written by tv/hw.py from the trained network: do not edit.\n"
    t += "// %d layers, %d bytes of RAM, %d bytes of flash\n" % (nl, ram, flash)
    assert ram + 144 <= 1024, "no room for the 144 bytes of filter state"
    t += "localparam TV_NL = %d;\n" % nl
    t += "localparam [9:0] TV_FE_BASE = 10'd%d;   // the front end's filter state: 16 bands x 9 bytes\n" % ram
    t += fn("tv_cin", 7, "cin", lambda v: v - 1) + fn("tv_cout", 7, "cout", lambda v: v - 1)
    t += fn("tv_k3", 1, "k", lambda v: int(v == 3)) + fn("tv_s2", 1, "stride", lambda v: int(v == 2))
    t += fn("tv_ibase", 10, "ibase") + fn("tv_fbase", 24, "fbase")
    t += "function [15:0] tv_coef(input [3:0] band, input [1:0] sel);\n  case ({band, sel})\n"
    for k, c in enumerate(frontend.COEF):
        for j in range(3):
            t += "    {4'd%d, 2'd%d}: tv_coef = 16'h%04x;\n" % (k, j, c[j] & 0xFFFF)
    t += "    default: tv_coef = 16'h0000;\n  endcase\nendfunction\n"
    return t


class Stream:
    """The reference: feed one column of 16 band levels per call."""
    def __init__(self, layers, threshold=None, actions=None):
        self.layers = layers
        self.threshold = THRESHOLD if threshold is None else int(threshold)
        self.actions = (list(COLOUR_ACTIONS if actions is None else actions) + [0] * MAX_CLASSES)[:MAX_CLASSES]
        self.lay, self.ram_size, _ = layout(layers)
        self.ram = [0] * 1024
        n = len(layers)
        self.wp = [0] * n
        self.par = [0] * n
        self.score = [0] * layers[-1][0].shape[0]
        self.armed = True
        self.lastk = 0           # the last word accepted
        self.leds = 0
        self.log = []            # ("L", layer, [outputs]) and ("S", [scores], accepted class, leds, last class)

    def frame(self, feat):
        lay = self.lay
        for c in range(16):
            self.ram[lay[0]["ibase"] + self.wp[0] * 16 + c] = int(feat[c])
        self.wp[0] = (self.wp[0] + 1) % lay[0]["k"]
        for li, (w, b, s, d) in enumerate(self.layers):
            L = lay[li]
            if L["stride"] == 2:
                self.par[li] ^= 1
                if self.par[li]:
                    return
            last = li == len(self.layers) - 1
            outs = []
            for o in range(L["cout"]):
                acc = int(b[o])
                for j in range(L["k"]):
                    slot = (self.wp[li] + j) % L["k"]
                    base = L["ibase"] + slot * L["cin"]
                    for c in range(L["cin"]):
                        acc += int(w[o, c, j]) * self.ram[base + c]
                outs.append(acc if last else min(255, max(0, acc >> SHIFT)))
            self.log.append(("L", li, outs))
            if last:
                self.score = [wrap24(sc - (sc >> 2) + a) for sc, a in zip(self.score, outs)]
                self.decide()
                return
            N = lay[li + 1]
            for o, v in enumerate(outs):
                self.ram[N["ibase"] + self.wp[li + 1] * N["cin"] + o] = v
            self.wp[li + 1] = (self.wp[li + 1] + 1) % N["k"]

    def decide(self):
        s = self.score
        bg = max(s[0], s[1])
        kw = max(range(2, len(s)), key=lambda i: (s[i], -i))      # the first of equal ones
        hit = 0
        if s[kw] - bg > self.threshold:
            # once per utterance: again only after the scores have fallen
            # back, or when a different word takes over
            if self.armed or kw != self.lastk:
                hit = kw
                self.lastk = kw
                op, mask = self.actions[kw] >> 5 & 3, self.actions[kw] & 0x1F
                self.leds = [self.leds | mask, self.leds & ~mask, mask, self.leds ^ mask][op]
            self.armed = False
        elif s[kw] <= bg:
            self.armed = True
        self.log.append(("S", list(s), hit, self.leds, self.lastk))


def wrap24(v):
    v &= 0xFFFFFF
    return v - (1 << 24) if v & 0x800000 else v


if __name__ == "__main__":
    layers = load_layers(sys.argv[1])
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    lay, ram, flash = layout(layers)
    open(os.path.join(root, "src", "net_params.vh"), "w").write(params_vh(layers))
    img = flash_image(layers)
    print("threshold %d, %d classes" % (THRESHOLD, layers[-1][0].shape[0]))
    open(os.path.join(root, "test", "flash.hex"), "w").write("\n".join("%02x" % v for v in img) + "\n")
    open(os.path.join(root, "test", "flash.bin"), "wb").write(img)
    for i, L in enumerate(lay):
        print("layer %d: %2d -> %2d, kernel %d, stride %d, RAM at %4d, flash at %6d" % (i, L["cin"], L["cout"], L["k"], L["stride"], L["ibase"], L["fbase"]))
    print("RAM %d bytes, flash %d bytes" % (ram, flash))
    per_frame = [L["cout"] * (2 + L["k"] * L["cin"]) for L in lay]
    print("flash bytes read in the busiest frame: %d" % sum(per_frame))
