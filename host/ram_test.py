#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""ram_test.py [WEIGHTS.npz] [--port=/dev/cu.usbmodem...] [--bank=3] [--noflash] [--seed=1]

The RAM test mode on the demo board: puts a flash image that asks for the mode
(5Ah in header byte 14) in a bank of its own, 3 unless told otherwise, so the
ordinary image in bank 0 stays; starts the chip with that bank selected; waits
for the mode; then writes random bytes to all 1024 addresses through the pins
and reads them back, twice (the second time the opposite bytes).

In the mode: ui_in is a byte and three uio pins are strobes (active high, one
at a time; with none high the RAM is read): uio[2] latches the byte as the
address's low 8 bits, uio[4] latches its low 2 bits as the address's high 2
bits, uio[1] writes the byte at the latched address;
uo_out is what the RAM returned.  Needs the bitstream on the board and mpremote."""
import os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, ".."))
from tv import hw

args = [a for a in sys.argv[1:] if not a.startswith("--")]
opt = dict((a[2:].split("=") + ["1"])[:2] for a in sys.argv[1:] if a.startswith("--"))
weights = args[0] if args else os.path.join(here, "..", "runs", "s64-multi", "weights.npz")
port = opt.get("port") or sorted(p for p in os.listdir("/dev") if p.startswith("cu.usbmodem"))[0]
port = port if port.startswith("/") else "/dev/" + port
bank, seed = int(opt.get("bank", 3)), int(opt.get("seed", 1))
build = os.path.join(here, "build")
os.makedirs(build, exist_ok=True)
open(os.path.join(build, "flash_ramtest.bin"), "wb").write(hw.flash_image(hw.load_layers(weights), ramtest=True))

BOARD = r'''
def ram_test(bank, seed):
    import random
    getattr(tt.shuttle, NAME).enable()
    tt.clock_project_PWM(16384000)
    tt.reset_project(True)
    ui = [Pin(G("ui_in%d" % i), Pin.OUT, value=(0xC0 & (bank << 6)) >> i & 1) for i in range(8)]
    for i, p in enumerate(ui):
        p.value(((bank << 6) >> i) & 1)
    tt.reset_project(False)
    time.sleep_ms(400)                       # the RAM's own test, then the first decision: the header is read
    # the strobes; only now, because until the mode is entered uio1, uio2 and uio4 are the flash's data pins
    op = {"write": Pin(G("uio1"), Pin.OUT, value=0), "low": Pin(G("uio2"), Pin.OUT, value=0), "high": Pin(G("uio4"), Pin.OUT, value=0)}
    def byte(v):
        for i in range(8):
            ui[i].value((v >> i) & 1)
    def do(what, v):
        byte(v)
        op[what].value(1)
        op[what].value(0)
    def out():
        return int(tt.uo_out.value) & 0xFF
    oe_ok = True
    random.seed(seed)
    data = [random.getrandbits(8) for _ in range(1024)]
    wrong, first = 0, None
    for rnd in range(2):
        for a in range(1024):
            do("low", a & 255); do("high", a >> 8); do("write", data[a] ^ (255 if rnd else 0))
        for a in range(1024):
            do("low", a & 255); do("high", a >> 8)
            got, want = out(), data[a] ^ (255 if rnd else 0)
            if got != want:
                wrong += 1
                if first is None:
                    first = (a, got, want)
    for p in ui + list(op.values()):
        p.init(Pin.IN)
    print("RAMTEST", wrong, first)
    print("DONE")


if DO_FLASH:
    flash_program("/tv/flash_ramtest.bin", BANK_N << 16)
ram_test(BANK_N, SEED_N)
'''


def mp(*a, **k):
    return subprocess.run(["mpremote", "connect", port] + list(a), capture_output=True, text=True, **k)


mp("mkdir", ":/tv")
for src, dst in ((os.path.join(here, "..", "fpga", "build", "tt_um_pettit_tiny_voice.bin"), ":/bitstreams/tt_um_pettit_tiny_voice.bin"),
                 (os.path.join(build, "flash_ramtest.bin"), ":/tv/flash_ramtest.bin")):
    r = mp("cp", src, dst)
    if r.returncode:
        sys.exit("copy failed: " + r.stderr[-300:])
script = open(os.path.join(here, "board_test.py")).read()
script = script[:script.index("\nif DO_FLASH:")]              # its definitions, without its own run
if "noflash" in opt:
    script = script.replace("DO_FLASH = True", "DO_FLASH = False")
open(os.path.join(build, "board_ramtest.py"), "w").write(script + BOARD.replace("BANK_N", str(bank)).replace("SEED_N", str(seed)))
r = mp("run", os.path.join(build, "board_ramtest.py"), timeout=300)
out = r.stdout + r.stderr
for line in out.split("\n"):
    if line.startswith("flash") or "Error" in line or "Traceback" in line or line.startswith("  File"):
        print(line)
res = [l for l in out.split("\n") if l.startswith("RAMTEST")]
if not res:
    print(out[-1500:])
    sys.exit("the board script did not finish")
wrong = int(res[0].split()[1])
print("RAM test mode, bank %d: 2 x 1024 bytes written and read back through the pins, %d wrong%s" % (
    bank, wrong, "" if not wrong else "; the first: address, read, expected " + res[0].split(None, 2)[2]))
sys.exit(1 if wrong else 0)
