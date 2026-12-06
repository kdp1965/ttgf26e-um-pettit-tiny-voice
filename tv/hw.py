"""The network as the chip runs it: one column of band levels at a time, with
three columns of history per layer in a 1 KB RAM and the weights streamed
from flash.  This file fixes the RAM layout and the flash image, writes the
parameter file the RTL includes, and has the streaming reference model the
RTL is checked against.

    python -m tv.hw runs/s64/weights.npz [--config=N] [--bright=32] [--balance=R,G,B] [--agc[=RELEASE]] [--perword] [--fast] [--ramtest] [--seven] [--beep] [--classview]
                                            -> src/net_params.vh, test/flash.hex, test/flash.bin

RAM: for every layer a buffer of K columns of its input (K = kernel size),
used as a ring: `wp` is the slot the next column is written to, which is
also the oldest column once it has been advanced.

Flash: a 32-byte header, then per layer, per output o: bias (2 bytes, low
first), then for each kernel tap (oldest column first) the weights of every
input channel; and at FF00h, the last 256 bytes of the 64 KB, a label per
class.  The header is what makes one chip serve any word set:

    0..2    the threshold, low byte first: a word is accepted when its score
            beats silence (class 0) and unknown (class 1) by more than this
    3       low half: the number of classes - 1 (classes 2 and up are words;
            16 at most).  High half: at which of the 16 clocks of the
            microphone's SCK period a bit is taken, as 7 XOR this (0: clock
            7, the last before SCK rises)
    4       configuration: A0h + bit 0 an I2C display on uio[7:6], bit 1
            WS2812 pixels on uo_out[2], bit 2 the debug stream on uo_out[3],
            bit 3 the game sounds a color's tone when the player says it;
            anything without Ah in the high half means none of them
    5..7    how bright the pixels' red, green and blue are (0..255 each)
    8..12   the color of each of the five pixels: bits 1..0 red, 3..2 green,
            5..4 blue, each 0 off, 1 a quarter, 2 half, 3 all of its level
    13      the automatic gain: bit 0 on (the gain pins are then ignored),
            bits 3..1 the most gain it may use as a power of two (6: x64),
            bits 5..4 the quiet time before a step up (0 2 s, 1 1 s, 2 4 s,
            3 0.5 s); bit 6: decide twice as often (the last convolution
            layer runs for every input column, whatever its stride).  The
            byte counts only with Ah in byte 4's high half.
    14      5Ah: the chip is a RAM tester from the first decision on (160 ms
            after reset) until the next reset: see src/tv_ramtest.v
    15      bit 0: seven pixels, not five.  In the game its four colors are
            then on pixels 0, 2, 4 and 6; otherwise every accepted word that
            has a color (below) paints the next pixel with it
            bit 1: outside the game, uo_out[7] sounds a tone for 0.2 s for
            every accepted word (a pitch per class) instead of changing level
            bit 2: uo_out[6:2] shows the class number of the last word, not
            the LEDs
            bits 5..3: the microphone's word starts this many SCK periods
            after the second one (two's complement, -4 .. 3; 0 is I2S)
            bit 6: the microphone's word is in the right half of the WS period
            bit 7: outside the game, words can start programs (below)
    16..31  per class, what accepting it does to the five LEDs: bits 4..0 are
            a mask, bits 6..5 say what to do with it: 0 turn those on, 1 turn
            those off, 2 show exactly those, 3 toggle those

Programs: at FE40h, per class 4 bytes: the address (in these 64 KB, low byte
first) of the program that accepting the word starts, and 01h if it has one
(anything else: none).  A program is a list of commands of 4 bytes, anywhere
between the weights and FE40h; `program_bytes` makes one from

    ("set", pixel, (red, green, blue))   pixel 0..6, or 7 for all of them
    ("tone", frames, half)               half period half * 128 clocks: 64000 / half Hz
    ("delay", frames)                    the next command is that many frames (20 ms) later
    ("leds", action)                     as a class's action byte
    ("loop", times)                      back to the start; 255: until another word
    ("end",)

Colors per word: at FE80h, per class 4 bytes: red, green, blue as the pixel is
to show them (brightness included), and 01h if the word has a color (anything
else: it has none).

Thresholds per word: at FEC0h, per class 4 bytes: a threshold of that word's
own, 3 bytes low first (the fourth is not used).  FFh as the third byte: the
word has none and the header's threshold is used.

Labels: per class 16 bytes, eight characters of two bytes (low first), each
the segments of a 14-segment character (bit 0 segment A ... bit 13 segment
N, bit 14 the decimal point; bit 15 set means blank).  The font is here
(FONT14), not in the chip.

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
# (the second word set's pink, purple and orange, classes 9 to 11, have no LED: they only paint pixels)
COLOUR_ACTIONS += [0, 0, 0]
# (and its "start" and "stop", classes 12 and 13, do what "on" and "off" do)
COLOUR_ACTIONS += [(SHOW << 5) | 0x1F, (SHOW << 5) | 0x00]
LABELS = ["", "", "RED", "GREEN", "BLUE", "YELLOW", "WHITE", "ON", "OFF", "PINK", "PURPLE", "ORANGE", "START", "STOP"]
COL_BASE = 0xFE80         # where the words' colors are
PRG_BASE = 0xFE40         # where the words' program addresses are
# the color words' colors at full brightness: (red, green, blue), or None
COLOURS = [None, None, (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0), (255, 255, 255), None, None,
           (255, 40, 90), (140, 0, 255), (255, 50, 0),             # pink, purple, orange
           None, None]                                             # start, stop
THR_BASE = 0xFEC0         # where the words' own thresholds are
AGC_RELEASE = {1000: 0, 500: 1, 2000: 2, 250: 3}      # blocks of 2 ms -> the header's code
# for runs/s64-multi, from tools/threshold_test.py (dev-set speakers); none below 2048
COLOUR_THRESHOLDS = [None, None, 3072, 3584, 4096, 2560, 2048, 6656, 7168]
# the same for a decision every 80 ms (tools/rate_perword.py)
COLOUR_THRESHOLDS_FAST = [None, None, 5120, 4608, 7168, 2048, 6144, 12800, 11264]
LABEL_BASE = 0xFF00       # where the labels are, in the 64 KB the image has
CFG_DISPLAY, CFG_PIXELS, CFG_DEBUG_PIN, CFG_ECHO_TONE = 1, 2, 4, 8

# 14-segment characters as the HT16K33 backpacks are wired: bit 0 A (top), 1 B,
# 2 C, 3 D (bottom), 4 E, 5 F, 6 G1 and 7 G2 (the middle bar's halves), 8 H
# (upper left diagonal), 9 J (upper middle), 10 K (upper right diagonal),
# 11 L (lower left diagonal), 12 M (lower middle), 13 N (lower right diagonal)
FONT14 = {
    " ": 0x0000, "-": 0x00C0, "+": 0x12C0, "*": 0x3FC0, "/": 0x0C00, "_": 0x0008, "?": 0x1083,
    "0": 0x0C3F, "1": 0x0006, "2": 0x00DB, "3": 0x008F, "4": 0x00E6, "5": 0x2069, "6": 0x00FD, "7": 0x0007, "8": 0x00FF, "9": 0x00EF,
    "A": 0x00F7, "B": 0x128F, "C": 0x0039, "D": 0x120F, "E": 0x00F9, "F": 0x0071, "G": 0x00BD, "H": 0x00F6, "I": 0x1209,
    "J": 0x001E, "K": 0x2470, "L": 0x0038, "M": 0x0536, "N": 0x2136, "O": 0x003F, "P": 0x00F3, "Q": 0x203F, "R": 0x20F3,
    "S": 0x00ED, "T": 0x1201, "U": 0x003E, "V": 0x0C30, "W": 0x2836, "X": 0x2D00, "Y": 0x1500, "Z": 0x0C09,
}


def label_patterns(text):
    """A label as its eight segment patterns."""
    text = (text or "").upper()
    assert len(text) <= 8, "a label is eight characters at most: " + text
    return [FONT14[c] for c in text] + [0] * (8 - len(text))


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


def pixel_levels(brightness=32, balance=(100, 100, 100)):
    """Header bytes 5..7: one brightness (0..255) and, per color, a percentage
    of it (red, green, blue), for pixels whose colors are not equally bright."""
    return [max(0, min(255, int(round(brightness * p / 100.0)))) for p in balance]


# the pixels' colors as (red, green, blue), each 0..3: red, green, blue, yellow, white
PALETTE = [(3, 0, 0), (0, 3, 0), (0, 0, 3), (3, 2, 0), (3, 3, 3)]


def word_colours(colours=None, brightness=32, balance=(100, 100, 100)):
    """Per class, the (red, green, blue) the pixels are sent for it, or None."""
    lv = pixel_levels(brightness, balance)
    cols = (list(COLOURS if colours is None else colours) + [None] * MAX_CLASSES)[:MAX_CLASSES]
    return [None if c is None else tuple((c[i] * lv[i] + 127) // 255 for i in range(3)) for c in cols]


def note(hz):
    """The half period (in units of 128 clocks) nearest to a frequency."""
    return max(1, min(255, int(round(64000.0 / hz))))


def program_bytes(cmds):
    """A program as the flash holds it: 4 bytes per command, END added."""
    out = bytearray()
    for c in list(cmds) + [("end",)]:
        if c[0] == "set":
            assert 0 <= c[1] <= 7
            out += bytes([0x40 | c[1]] + [int(v) & 255 for v in c[2]])
        elif c[0] == "tone":
            out += bytes([0x80, c[1] & 255, c[2] & 255, 0])
        elif c[0] == "delay":
            out += bytes([0xC0, c[1] & 255, 0, 0])
        elif c[0] == "leds":
            out += bytes([0x02, c[1] & 127, 0, 0])
        elif c[0] == "loop":
            out += bytes([0x01, c[1] & 255, 0, 0])
        elif c[0] == "end":
            out += bytes(4)
        else:
            raise ValueError(c)
    return bytes(out)


def demo_programs(level=40):
    """Programs for some of the color words, for seven pixels: "on" sweeps
    the chain in seven colors with a rising scale, "off" (which wipes the
    pixels by itself) has a falling one, "white" twinkles until the next
    word, "yellow" plays a few notes while the chain blinks."""
    v, h = level, level // 2
    rainbow = [(v, 0, 0), (v, h // 2, 0), (v, h, 0), (0, v, 0), (0, h, h), (0, 0, v), (h, 0, v)]
    scale = [262, 294, 330, 349, 392, 440, 494, 523]
    sweep = [("set", 7, (0, 0, 0))]
    for i in range(7):
        sweep += [("set", i, rainbow[i]), ("tone", 4, note(scale[i])), ("delay", 5)]
    sweep += [("tone", 10, note(scale[7])), ("delay", 10)]
    fall = []
    for i in range(7, -1, -2):
        fall += [("tone", 4, note(scale[i])), ("delay", 5)]
    twinkle = []
    for i in (2, 5, 0, 3, 6, 1, 4):
        twinkle += [("set", i, (v, v, v)), ("delay", 3), ("set", i, (h // 4, h // 4, h // 2)), ("delay", 4)]
    twinkle += [("loop", 255)]
    tune = []
    for i, n in enumerate((0, 2, 4, 7, 4, 7)):
        tune += [("set", 7, rainbow[(2 * i) % 7] if i % 2 == 0 else (0, 0, 0)), ("tone", 6, note(scale[n])), ("delay", 8)]
    tune += [("set", 7, (0, 0, 0))]
    return [None, None, None, None, None, tune, twinkle, sweep, fall]


def flash_image(layers, threshold=None, actions=None, labels=None, config=0, brightness=32, balance=(100, 100, 100), palette=None,
                thresholds=None, agc=None, fast=False, ramtest=False, seven=False, colours=None, beep=False, class_view=False, mic=None,
                programs=None):
    """The 64 KB a bank of the flash holds.  labels: a string per class (the
    color words' by default); config: CFG_* bits added together; brightness
    and balance: see pixel_levels; palette: five (red, green, blue), each 0..3;
    thresholds: per class a threshold of its own or None; agc: None, or
    dict(release=1000, gmax=6) to turn the automatic gain on; fast: a
    decision every 80 ms instead of every 160; seven: seven pixels; colours:
    per class (red, green, blue) at full brightness or None (the color
    words' by default), stored scaled by brightness and balance; programs:
    per class a list of commands (see program_bytes) or None; given at all,
    it turns the programs on."""
    agc_byte = 0 if agc is None else 1 | int(agc.get("gmax", 6)) << 1 | AGC_RELEASE[int(agc.get("release", 1000))] << 4
    agc_byte |= 0x40 if fast else 0
    # the microphone's timing: dict(phase=7, start=1, right=False) is what the chip does unasked
    mic = dict(mic or {})
    m_ph = (int(mic.get("phase", 7)) ^ 7) & 15
    m_off = int(mic.get("start", 1)) - 1
    assert -4 <= m_off <= 3
    b15_mic = (m_off & 7) << 3 | (0x40 if mic.get("right") else 0)
    pal = [r | g << 2 | b << 4 for r, g, b in (PALETTE if palette is None else palette)]
    assert len(pal) == 5
    ncls = layers[-1][0].shape[0]
    assert 3 <= ncls <= MAX_CLASSES
    actions = list(COLOUR_ACTIONS if actions is None else actions)
    actions = (actions + [0] * MAX_CLASSES)[:MAX_CLASSES]
    labels = (list(LABELS if labels is None else labels) + [""] * MAX_CLASSES)[:MAX_CLASSES]
    thr = THRESHOLD if threshold is None else int(threshold)
    cfg = 0xA0 | int(config)
    img = bytearray(thr.to_bytes(3, "little") + bytes([(ncls - 1) | m_ph << 4, cfg] + pixel_levels(brightness, balance) + pal + [agc_byte, 0x5A if ramtest else 0, (1 if seven else 0) | (2 if beep else 0) | (4 if class_view else 0) | b15_mic | (0x80 if programs is not None else 0)]) + bytes(actions))
    assert len(img) == HEADER
    for (w, b, s, d) in layers:
        co, ci, k = w.shape
        for o in range(co):
            img += int(b[o]).to_bytes(2, "little", signed=True)
            for j in range(k):
                img += bytes(int(v) & 0xFF for v in w[o, :, j])
    table = b""
    for cmds in (list(programs or []) + [None] * MAX_CLASSES)[:MAX_CLASSES]:
        if cmds is None:
            table += bytes([0xFF] * 4)
        else:
            table += len(img).to_bytes(2, "little") + b"\x01\x00"
            img += program_bytes(cmds)
    assert len(img) <= PRG_BASE, "the weights and programs run into the tables"
    img += bytes([0xFF]) * (PRG_BASE - len(img)) + table
    for c in word_colours(colours, brightness, balance):
        img += bytes([0xFF] * 4) if c is None else bytes(list(c) + [1])
    for t in (list(thresholds or []) + [None] * MAX_CLASSES)[:MAX_CLASSES]:
        img += bytes([0xFF] * 4) if t is None else int(t).to_bytes(3, "little") + b"\x00"
    for text in labels:
        for p in label_patterns(text):
            img += bytes([p & 0xFF, p >> 8])
    return bytes(img)


class Display:
    """What tv_display shows for the word last accepted, frame by frame."""
    T_HOLD, T_STEP = 40, 15

    def __init__(self, labels=None):
        labels = (list(LABELS if labels is None else labels) + [""] * MAX_CLASSES)[:MAX_CLASSES]
        self.pats = [label_patterns(t) for t in labels]
        self.ch, self.len, self.pos, self.tmr = [0] * 8, 0, 0, 0

    def load(self, k):
        self.ch = list(self.pats[k])
        self.len = max([i + 1 for i in range(8) if self.ch[i]] or [0])
        self.pos, self.tmr = 0, self.T_HOLD

    def tick(self):
        if self.len <= 4:
            return
        if self.tmr:
            self.tmr -= 1
        elif self.pos == self.len - 4:
            self.pos, self.tmr = 0, self.T_HOLD
        else:
            self.pos += 1
            self.tmr = self.T_HOLD if self.pos == self.len - 4 else self.T_STEP

    def window(self):
        return self.ch[self.pos:self.pos + 4]


def painted_frame(px):
    """The 21 bytes tv_pixels sends for seven painted pixels: green, red, blue each."""
    out = []
    for r, g, b in px:
        out += [g, r, b]
    return out


def pixel_frame(leds, levels=(32, 32, 32), palette=None):
    """The 15 bytes tv_pixels sends for the five LEDs: green, red, blue per pixel."""
    part = lambda level, n: [0, level >> 2, level >> 1, level][n]
    grb = [(part(levels[1], g), part(levels[0], r), part(levels[2], b)) for r, g, b in (PALETTE if palette is None else palette)]
    out = []
    for i in range(5):
        out += list(grb[i]) if leds >> i & 1 else [0, 0, 0]
    return out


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
    def __init__(self, layers, threshold=None, actions=None, thresholds=None, fast=False, colours=None, image=None):
        self.layers = layers
        self.image = image           # the flash image, if words can start programs (its header says)
        self.prog = False            # ... which the chip knows once it has read the header
        self.prun, self.pc, self.pstart, self.pwait, self.ploop = False, 0, 0, 0, 0
        self.fn = 0                  # frames so far
        self.tones = []              # [half period in clocks, first frame, frames, frame it was cut short
                                     # in or None, whether it started in the middle of a frame (a word's)]
        self.beep = image is not None and bool(image[15] & 2)       # every word has a tone
        self.colours = (list(colours or []) + [None] * MAX_CLASSES)[:MAX_CLASSES]   # as word_colours gives them
        self.px = [(0, 0, 0)] * 7    # the painted pixels ...
        self.ptr = 0                 # ... and which is next
        self.fast = fast             # the flash asks for a decision twice as often ...
        self.fast_on = False         # ... which the chip knows once it has read the header
        self.threshold = THRESHOLD if threshold is None else int(threshold)
        self.thresholds = (list(thresholds or []) + [None] * MAX_CLASSES)[:MAX_CLASSES]     # a word's own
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

    def tick(self):
        """The start of a frame: the running program's next commands.  Call
        it before `frame`; what the pixels are sent in this frame comes after it."""
        self.fn += 1
        if not self.prun:
            return
        if self.pwait > 1:
            self.pwait -= 1
            return
        self.pwait = 0
        for _ in range(16):
            op, a, b, c = self.image[self.pc:self.pc + 4]
            self.pc = (self.pc + 4) & 0xFFFF
            kind = op >> 6
            if kind == 1:
                n = op & 7
                self.px = [(a, b, c) if n in (7, i) else p for i, p in enumerate(self.px)]
            elif kind == 2:
                self.cut()
                if b:
                    self.tones.append([b * 128, self.fn, a, None, False])
            elif kind == 3:
                self.pwait = a
                return
            elif op & 3 == 1 and (a == 255 or self.ploop != a):
                self.pc = self.pstart
                self.ploop += a != 255
            elif op & 3 == 2:
                mask = a & 0x1F
                self.leds = [self.leds | mask, self.leds & ~mask, mask, self.leds ^ mask][a >> 5 & 3]
            else:
                self.prun = False
                return

    def cut(self):
        """The tone that sounds, if one does, ends in this frame."""
        if self.tones and self.tones[-1][3] is None and self.fn < self.tones[-1][1] + self.tones[-1][2]:
            self.tones[-1][3] = self.fn

    def frame(self, feat):
        lay = self.lay
        for c in range(16):
            self.ram[lay[0]["ibase"] + self.wp[0] * 16 + c] = int(feat[c])
        self.wp[0] = (self.wp[0] + 1) % lay[0]["k"]
        for li, (w, b, s, d) in enumerate(self.layers):
            L = lay[li]
            if L["stride"] == 2 and not (self.fast_on and li == len(self.layers) - 2):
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
                self.fast_on = self.fast          # the header is read before the last layer runs
                self.prog = self.image is not None and bool(self.image[15] & 0x80)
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
        if s[kw] - bg > (self.threshold if self.thresholds[kw] is None else self.thresholds[kw]):
            # once per utterance: again only after the scores have fallen
            # back, or when a different word takes over
            if self.armed or kw != self.lastk:
                hit = kw
                self.lastk = kw
                self.prun, self.ploop = False, 0          # a program that is running stops, and its tone
                self.cut()
                if self.beep:
                    self.tones.append([(40 - kw) * 512, self.fn, 10, None, True])
                if self.prog and self.image[PRG_BASE + 4 * kw + 2] == 1:
                    self.pc = self.pstart = int.from_bytes(self.image[PRG_BASE + 4 * kw:PRG_BASE + 4 * kw + 2], "little")
                    self.prun, self.pwait = True, 0
                op, mask = self.actions[kw] >> 5 & 3, self.actions[kw] & 0x1F
                self.leds = [self.leds | mask, self.leds & ~mask, mask, self.leds ^ mask][op]
                if op == SHOW and mask == 0:              # "off": the painted pixels are wiped
                    self.px, self.ptr = [(0, 0, 0)] * 7, 0
                if self.colours[kw] is not None:          # a word with a color paints the next pixel
                    self.px[self.ptr] = tuple(self.colours[kw])
                    self.ptr = (self.ptr + 1) % 7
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
    opt = dict((a[2:].split("=") + ["1"])[:2] for a in sys.argv[2:] if a.startswith("--"))
    img = flash_image(layers, config=int(opt.get("config", 0)), brightness=int(opt.get("bright", 32)),
                      balance=tuple(int(v) for v in opt.get("balance", "100,100,100").split(",")),
                      agc=dict(release=1000 if opt["agc"] == "1" else int(opt["agc"])) if "agc" in opt else None,
                      thresholds=(COLOUR_THRESHOLDS_FAST if "fast" in opt else COLOUR_THRESHOLDS) if "perword" in opt else None,
                      fast="fast" in opt, ramtest="ramtest" in opt, seven="seven" in opt, beep="beep" in opt, class_view="classview" in opt)
    print("threshold %d, %d classes" % (THRESHOLD, layers[-1][0].shape[0]))
    open(os.path.join(root, "test", "flash.hex"), "w").write("\n".join("%02x" % v for v in img) + "\n")
    open(os.path.join(root, "test", "flash.bin"), "wb").write(img)
    for i, L in enumerate(lay):
        print("layer %d: %2d -> %2d, kernel %d, stride %d, RAM at %4d, flash at %6d" % (i, L["cin"], L["cout"], L["k"], L["stride"], L["ibase"], L["fbase"]))
    print("RAM %d bytes, flash %d bytes" % (ram, flash))
    per_frame = [L["cout"] * (2 + L["k"] * L["cin"]) for L in lay]
    print("flash bytes read in the busiest frame: %d" % sum(per_frame))
