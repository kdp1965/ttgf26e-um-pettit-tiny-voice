# SPDX-License-Identifier: Apache-2.0
# Runs on the Tiny Tapeout demo board (MicroPython, TTDBv3 with the FPGA
# breakout and a QSPI PMOD on the bidirectional port).  host/fpga_test.py
# copies the files this needs and runs it.
#
#   1. programs /tv/flash.bin into the PMOD's flash, with a design loaded
#      that leaves the bidirectional pins alone
#   2. loads Tiny Voice, plays /tv/audio.bin into ui_in[0] as an I2S
#      microphone would (PIO, fed by two chained DMA channels), and prints
#      every word the design accepts:  E <ms> <class>
import os, sys, time, rp2, machine
from machine import Pin
from ttboard.boot.demoboard_detect import DemoboardDetect
from ttboard.demoboard import DemoBoard

IDLE = "tt_um_pettit_adpcm"          # a micro tile design: its top has no uio pins
NAME = "tt_um_pettit_tiny_voice"
DO_FLASH = True
GAIN = 0                             # the design's microphone gain setting, ui_in[3:2]

DemoboardDetect.probe()
tt = DemoBoard()
G = lambda n: getattr(tt.pins, n).gpio_num
CS, D0, D1, SCK, D2, D3, RA, RB = [G("uio%d" % i) for i in range(8)]


def flash_program(path):
    getattr(tt.shuttle, IDLE).enable()
    tt.reset_project(True)
    cs = Pin(CS, Pin.OUT, value=1)
    hold = [Pin(p, Pin.OUT, value=1) for p in (D2, D3, RA, RB)]      # WP#, HOLD# and the two RAM selects high
    spi = machine.SoftSPI(baudrate=2000000, polarity=0, phase=0, sck=Pin(SCK), mosi=Pin(D0), miso=Pin(D1))
    def cmd(tx, n=0):
        cs(0); spi.write(tx); r = spi.read(n) if n else None; cs(1); return r
    def busy():
        while cmd(b"\x05", 1)[0] & 1:
            pass
    jedec = cmd(b"\x9f", 3)
    print("flash JEDEC id", " ".join("%02x" % b for b in jedec))
    if jedec[0] in (0x00, 0xff):
        raise RuntimeError("no flash answered: is the QSPI PMOD on the bidirectional port?")
    sr2 = cmd(b"\x35", 1)[0]
    if not sr2 & 2:
        cmd(b"\x06"); cmd(bytes([0x31, sr2 | 2])); busy()
        sr2 = cmd(b"\x35", 1)[0]
    print("status register 2: %02x (QE %s)" % (sr2, "set" if sr2 & 2 else "NOT SET"))
    data = open(path, "rb").read()
    for a in range(0, len(data), 65536):
        cmd(b"\x06"); cmd(bytes([0xd8, a >> 16, (a >> 8) & 255, 0])); busy()
    for a in range(0, len(data), 256):
        cmd(b"\x06"); cmd(bytes([0x02, a >> 16, (a >> 8) & 255, 0]) + data[a:a + 256]); busy()
    cs(0); spi.write(b"\x03\x00\x00\x00"); back = spi.read(len(data)); cs(1)
    ok = back == data
    print("flash: %d bytes programmed, read back %s" % (len(data), "the same" if ok else "DIFFERENT"))
    for p in (CS, D0, D1, SCK, D2, D3, RA, RB):
        Pin(p, Pin.IN, pull=None)
    return ok


# One sample per pull, 16 bits, least significant first: the file holds the
# samples bit-reversed, so the most significant bit goes out first.
# in_base is uo_out[0] (SCK); uo_out[1] is WS.
@rp2.asm_pio(out_init=rp2.PIO.OUT_LOW, out_shiftdir=rp2.PIO.SHIFT_RIGHT, autopull=True, pull_thresh=16)
def mic():
    wrap_target()
    wait(1, pin, 1)
    wait(0, pin, 1)                  # WS falls: the sample period begins
    wait(1, pin, 0)
    wait(0, pin, 0)                  # the second SCK period begins
    set(x, 15)
    label("bit")
    out(pins, 1)
    wait(1, pin, 0)
    wait(0, pin, 0)
    jmp(x_dec, "bit")
    mov(pins, null)
    wrap()


def play(path):
    getattr(tt.shuttle, NAME).enable()
    tt.clock_project_PWM(16384000)
    tt.reset_project(True)
    Pin(G("ui_in1"), Pin.OUT, value=1)    # ui_in[1]: show the class number (the SDK leaves the inputs to the DIP switches)
    Pin(G("ui_in2"), Pin.OUT, value=GAIN & 1)
    Pin(G("ui_in3"), Pin.OUT, value=(GAIN >> 1) & 1)
    pio = rp2.PIO(1)
    pio.gpio_base(Pin(16))
    sm = rp2.StateMachine(4, mic, out_base=Pin(G("ui_in0")), in_base=Pin(G("uo_out0")))
    BLOCK = 16384
    f = open(path, "rb")
    left = os.stat(path)[6]
    bufs = [bytearray(BLOCK), bytearray(BLOCK)]
    dma = [rp2.DMA(), rp2.DMA()]
    def abort():
        # CHAN_ABORT (RP2350: DMA base + 0x464): a channel that was cut off
        # while waiting for the PIO stays busy, and would not start again
        mask = (1 << dma[0].channel) | (1 << dma[1].channel)
        machine.mem32[0x50000464] = mask
        while machine.mem32[0x50000464] & mask:
            pass
    abort()
    TXF = 0x50300010                 # PIO1 TXF0; its DREQ is 8
    def ctrl(i, chain):
        return dma[i].pack_ctrl(size=1, inc_read=True, inc_write=False, treq_sel=8, chain_to=dma[i ^ 1 if chain else i].channel)
    def load(i):
        nonlocal left
        n = min(BLOCK, left)
        if n:
            f.readinto(memoryview(bufs[i])[:n])
            left -= n
            dma[i].config(read=bufs[i], write=TXF, count=n // 2, ctrl=ctrl(i, True), trigger=False)
        return n
    events = []
    last = -1
    def poll(t0):
        nonlocal last
        v = int(tt.uo_out.value)
        key = (v >> 2) & 0x3f        # the toggle, valid and class bits
        if key != last:
            if last != -1:
                events.append((time.ticks_diff(time.ticks_ms(), t0), (v >> 2) & 15))
            last = key
    try:
        load(0)
        more = load(1)
        if not more:
            dma[0].ctrl = ctrl(0, False)
        sm.active(1)
        dma[0].active(1)
        t0 = time.ticks_ms()
        tt.reset_project(False)      # SCK and WS start now: the first word goes into the second sample period
        poll(t0)
        cur = 0
        while True:
            while dma[cur].active():
                poll(t0)
                time.sleep_ms(4)
            if not more:
                break
            more = load(cur)
            if not more:
                dma[cur ^ 1].ctrl = ctrl(cur ^ 1, False)
            cur ^= 1
        for _ in range(100):
            poll(t0); time.sleep_ms(4)
    finally:
        # Stop the two channels before closing them: closing one that is
        # still running, chained to the other, leaves the DMA in a state in
        # which later runs play nothing until the board is power-cycled.
        for i in (0, 1):
            dma[i].ctrl = ctrl(i, False)
        for i in (0, 1):
            dma[i].active(0)
        abort()
        sm.active(0)
        dma[0].close(); dma[1].close()
        Pin(G("ui_in0"), Pin.IN)
    print("clock", tt.auto_clocking_freq if hasattr(tt, "auto_clocking_freq") else "?", "system", machine.freq())
    for t, c in events:
        print("E", t, c)
    print("DONE", len(events))


if DO_FLASH:
    flash_program("/tv/flash.bin")
play("/tv/audio.bin")
