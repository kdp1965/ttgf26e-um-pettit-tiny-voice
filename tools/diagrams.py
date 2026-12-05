"""diagrams.py   Writes the block diagrams in docs/ as AscEE text (docs/*.txt)
and renders each as a light and a dark PNG.  The drawings are placed on a
character grid by the small helpers below, so that every box and arrow lands
on the cells AscEE expects.   ASCEE=/path/to/ascee python tools/diagrams.py"""
import os, subprocess, sys

ASCEE = os.environ.get("ASCEE", os.path.expanduser("~/projects/ascee/ascee.new/ascee"))
DOCS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs")
TAGS = """
{:pb blend cC0C0FF cE0E0FF text cBLK line cBLK border cBLK border-width 0}
{:py blend cE0E090 cFFFFB0 stroke 0 text cBLK line cBLK}
{:pr blend cFFC0C0 cFFE8E8 stroke 0 text cBLK line cBLK}
{:pw blend cE8E8E8 cF8F8F8 stroke 0 text cBLK line cBLK}
{:pt blend cE2C49C cFADCB4 stroke 0 text cBLK}
{:pg blend cB8E8C0 cDCF8E0 stroke 0 text cBLK line cBLK}
{:FILE theme light font-size 12 scale 1.0}
"""


class Canvas:
    def __init__(self, w, h):
        self.g = [[" "] * w for _ in range(h)]

    def put(self, x, y, s):
        for i, c in enumerate(s):
            self.g[y][x + i] = c

    def box(self, x, y, w, h, lines, tag):
        """Outline at (x, y), w wide and h tall; the text centred; the paint tag on the last inner row."""
        self.put(x, y, "+" + "-" * (w - 2) + "+")
        self.put(x, y + h - 1, "+" + "-" * (w - 2) + "+")
        for r in range(1, h - 1):
            self.g[y + r][x] = "|"
            self.g[y + r][x + w - 1] = "|"
        assert all(len(t) <= w - 4 for t in lines), (lines, w)      # text that touches the border undoes the box
        assert len(lines) <= h - 3, (lines, h)                      # the last inner row is the tag's
        top = y + 1 + (h - 3 - len(lines)) // 2
        for i, s in enumerate(lines):
            pad = w - 2 - len(s)
            self.put(x + 1 + pad // 2, top + i, s)
        self.put(x + w - 2 - len(tag) - 2, y + h - 2, "{%s}" % tag)

    def right(self, x1, x2, y, label=None, both=False):
        """From a box's right border at x1 to the box whose left border is at x2."""
        self.g[y][x1] = "+"
        self.put(x1 + 1, y, "-" * (x2 - x1 - 2) + ">")
        if both:
            self.g[y][x1] = "|"
            self.g[y][x1 + 1] = "<"
        if label:
            self.put(x1 + 1 + (x2 - x1 - 1 - len(label)) // 2, y - 1, label)

    def left(self, x1, x2, y, label=None):
        """From a box's left border at x2 back to the box whose right border is at x1."""
        self.g[y][x2] = "+"
        self.put(x1 + 1, y, "<" + "-" * (x2 - x1 - 2))
        if label:
            self.put(x1 + 1 + (x2 - x1 - 1 - len(label)) // 2, y - 1, label)

    def down(self, x, y1, y2, both=False):
        """From a box's bottom border at row y1 to the box whose top border is at row y2."""
        self.g[y1][x] = "+"
        for r in range(y1 + 1, y2 - 1):
            self.g[r][x] = "|"
        self.g[y2 - 1][x] = "v"
        if both:
            self.g[y1][x] = "-"
            self.g[y1 + 1][x] = "^"

    def text(self):
        return "\n".join("".join(r).rstrip() for r in self.g) + "\n" + TAGS


def system():
    c = Canvas(116, 23)
    c.box(1, 2, 15, 9, ["I2S", "microphone"], "py")
    c.box(30, 2, 19, 9, ["Front end", "16 band filters", "log levels"], "pb")
    c.box(61, 2, 19, 9, ["Network", "engine", "5 layers x 64"], "pb")
    c.box(92, 2, 15, 9, ["Decision", "threshold,", "LED action"], "pb")
    c.left(15, 30, 4, "SCK 1 MHz")
    c.left(15, 30, 6, "WS 16 kHz")
    c.right(15, 30, 8, "SD")
    c.right(48, 61, 6, "16 bytes")
    c.put(50, 7, "per 20 ms")
    c.right(79, 92, 6, "scores")
    c.put(81, 7, "per 160 ms")
    c.g[6][106] = "+"
    c.put(107, 6, "------>")
    c.put(108, 5, "uo_out")
    c.box(30, 15, 50, 6, ["1 KB RAM: one 1024 x 8 SRAM macro", "column history 880 B, filter state 144 B"], "pr")
    c.down(39, 10, 15, both=True)
    c.down(66, 10, 15, both=True)
    c.box(88, 15, 26, 6, ["QSPI flash:", "header, 53 KB weights"], "py")
    c.g[10][75] = "+"
    c.put(75, 11, "|")
    c.put(75, 12, "+" + "-" * 25 + "+")
    c.put(101, 13, "|")
    c.put(101, 14, "v")
    c.put(78, 11, "uio: QSPI")
    return c.text()


def frontend():
    c = Canvas(132, 22)
    c.box(1, 2, 14, 7, ["I2S", "receiver"], "pw")
    c.box(23, 2, 19, 7, ["Difference", "x[n] - x[n-2]"], "pb")
    c.box(50, 2, 22, 7, ["Band filter", "two poles, Q14", "coefficients"], "pb")
    c.box(80, 2, 20, 7, ["Level sum", "of magnitudes"], "pb")
    c.box(108, 2, 20, 7, ["Log level", "1/8 octave steps", "0 to 255"], "pb")
    c.right(14, 23, 5, "x")
    c.right(41, 50, 5, "d")
    c.right(71, 80, 5, "y")
    c.right(99, 108, 5, "acc")
    c.box(50, 14, 50, 6, ["Shared RAM: 9 bytes per band", "two filter values and the sum, 3 bytes each"], "pr")
    c.down(61, 8, 14, both=True)
    c.down(90, 8, 14, both=True)
    c.box(108, 14, 20, 6, ["Shared RAM:", "16 level bytes"], "pr")
    c.down(118, 8, 14)
    c.put(1, 12, "Per 16 kHz sample: the 16 bands in turn,")
    c.put(1, 13, "one multiplier, 4 bits of the")
    c.put(1, 14, "coefficient per clock.")
    c.put(1, 16, "Per 320 samples: one level per band.")
    return c.text()


def network():
    c = Canvas(128, 19)
    xs = [1, 22, 43, 64, 85, 106]
    names = [["Layer 1", "16 -> 64"], ["Layer 2", "64 -> 64", "stride 2"], ["Layer 3", "64 -> 64"],
             ["Layer 4", "64 -> 64", "stride 2"], ["Layer 5", "64 -> 64", "stride 2"], ["Linear", "64 -> classes"]]
    rates = ["50 per s", "25 per s", "25 per s", "12.5 per s", "6.25 per s", "6.25 per s"]
    for x, n, r in zip(xs, names, rates):
        c.box(x, 2, 17, 7, n, "pb")
        c.put(x + (17 - len(r)) // 2, 9, r)
    for a, b in zip(xs[:-1], xs[1:]):
        c.right(a + 16, b, 5)
    c.box(98, 13, 28, 5, ["Running scores", "one per class"], "pg")
    c.down(120, 8, 13)
    c.put(1, 13, "Every layer keeps its last three input columns in the RAM")
    c.put(1, 14, "and reads its weights, one byte per four clocks, from the flash.")
    return c.text()


def training():
    c = Canvas(132, 20)
    c.box(1, 2, 21, 7, ["Speech Commands,", "Spoken Words", "Corpus"], "py")
    c.box(30, 2, 21, 7, ["3 second windows:", "1 to 3 words,", "noise, level"], "pw")
    c.box(59, 2, 23, 7, ["Integer front end", "frontend.py"], "pb")
    c.box(90, 2, 38, 7, ["Training: float with batch norm,", "fold, then integer weights", "train_stream.py"], "pb")
    c.right(21, 30, 5)
    c.right(50, 59, 5)
    c.right(81, 90, 5)
    c.box(90, 13, 38, 5, ["weights.npz and the threshold"], "pt")
    c.down(109, 8, 13)
    c.box(44, 13, 38, 5, ["hw.py: flash image and the", "reference model of the chip"], "pb")
    c.left(81, 90, 15)
    c.box(1, 13, 35, 5, ["RTL in simulation: every", "value equal, check.py"], "pg")
    c.left(35, 44, 15)
    return c.text()


if __name__ == "__main__":
    for name, fn in (("system", system), ("frontend", frontend), ("network", network), ("training", training)):
        path = os.path.join(DOCS, "tv_%s.txt" % name)
        open(path, "w").write(fn())
        if os.path.exists(ASCEE):
            subprocess.check_call([ASCEE, "-t", "light", "-o", os.path.join(DOCS, "tv_%s.png" % name), path], stdout=subprocess.DEVNULL)
            subprocess.check_call([ASCEE, "-d", "-o", os.path.join(DOCS, "tv_%s_dark.png" % name), path], stdout=subprocess.DEVNULL)
        print(path)
