#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""live.py [--port=/dev/cu.usbmodem...] [--gain=1.0] [--chipgain=0] [--leds] [--game] [--nobeep] [--bank=0] [--file=CLIP.raw] [--noreset]

Say words to Tiny Voice on the FPGA breakout.  This computer's microphone is
captured at 16 kHz and streamed over the board's USB serial port; the board's
RP2350 feeds it to the design as an I2S microphone would, and every word the
design accepts is printed.  Ctrl-C stops.

--leds       the flash image shows the five LEDs on uo_out[6:2], as images do
             unless made with the class view (the words are then printed from
             the LED pattern's change)
--gain=G     multiply the samples on this computer (the level meter should
             peak around -15 dB)
--chipgain=N the design's own gain setting, ui_in[3:2]: 0 x1, 1 x4, 2 x16, 3 x64
--game       the memory game (ui_in[4]): say "on", watch the colors, say them
             back; "off" stops.  The game's tones are played on this computer,
             since the demo board has no buzzer on uo_out[7].
--nobeep     in the game, do not play the tones on this computer (a buzzer on
             uo_out[7] does it)
--bank=N     which 64 KB of the flash holds the weights (ui_in[7:6])
--file=F     stream a file of 16-bit little-endian 16 kHz samples instead of
             the microphone (a test of the path)

The flash must hold the weights and the board the bitstream: run
host/fpga_test.py once first."""
import os, queue, sys, time
here = os.path.dirname(os.path.abspath(__file__))
import numpy as np
from mpremote.transport_serial import SerialTransport

CLASSES = ["silence", "unknown", "red", "green", "blue", "yellow", "white", "on", "off",
           "pink", "purple", "orange", "start", "stop"]          # (the last five: the second word set)
BLOCK = 1024                         # samples per block: 64 ms

BOARD = r'''
import sys, time, micropython, rp2, machine
from machine import Pin
from ttboard.boot.demoboard_detect import DemoboardDetect
from ttboard.demoboard import DemoBoard
DemoboardDetect.probe()
tt = DemoBoard()
G = lambda n: getattr(tt.pins, n).gpio_num

# One sample per WS period, least significant bit first (the samples arrive
# bit-reversed).  With nothing in the FIFO the sample is zero, not a stall.
@rp2.asm_pio(out_init=rp2.PIO.OUT_LOW, out_shiftdir=rp2.PIO.SHIFT_RIGHT)
def mic():
    set(x, 0)
    wrap_target()
    wait(1, pin, 1)
    wait(0, pin, 1)
    wait(1, pin, 0)
    wait(0, pin, 0)
    pull(noblock)
    set(y, 15)
    label("bit")
    out(pins, 1)
    wait(1, pin, 0)
    wait(0, pin, 0)
    jmp(y_dec, "bit")
    mov(pins, null)
    wrap()

def run(mode, chipgain, game, bank):
    tt.shuttle.tt_um_pettit_tiny_voice.enable()
    tt.clock_project_PWM(16384000)
    tt.reset_project(True)
    Pin(G("ui_in1"), Pin.OUT, value=1)               # uo_out[7] enabled
    Pin(G("ui_in2"), Pin.OUT, value=chipgain & 1)
    Pin(G("ui_in3"), Pin.OUT, value=(chipgain >> 1) & 1)
    Pin(G("ui_in4"), Pin.OUT, value=game)
    Pin(G("ui_in5"), Pin.OUT, value=0)
    Pin(G("ui_in6"), Pin.OUT, value=bank & 1)
    Pin(G("ui_in7"), Pin.OUT, value=(bank >> 1) & 1)
    # in game mode uo_out[7] is the tone: count its edges to know when one sounds
    edges = [0]
    def edge(p):
        edges[0] += 1
    if game:
        Pin(G("uo_out7"), Pin.IN).irq(handler=edge, trigger=Pin.IRQ_RISING)
    rp2.PIO(1).gpio_base(Pin(16))
    sm = rp2.StateMachine(4, mic, out_base=Pin(G("ui_in0")), in_base=Pin(G("uo_out0")))
    N = %d
    bufs = [bytearray(2 * N), bytearray(2 * N)]
    mvs = [memoryview(b) for b in bufs]
    dma = [rp2.DMA(), rp2.DMA()]
    def abort():
        # CHAN_ABORT (RP2350: DMA base + 0x464): a channel that was cut off
        # while waiting for the PIO stays busy, and would not start again
        mask = (1 << dma[0].channel) | (1 << dma[1].channel)
        machine.mem32[0x50000464] = mask
        while machine.mem32[0x50000464] & mask:
            pass
    abort()
    inp = sys.stdin.buffer
    hdr = bytearray(1)
    def ctrl(i, chain):
        return dma[i].pack_ctrl(size=1, inc_read=True, inc_write=False, treq_sel=8, chain_to=dma[i ^ 1 if chain else i].channel)
    stats = [0, 0, 0]                 # blocks, slowest load (ms), loads that finished after their turn began
    def load(i):
        t0 = time.ticks_ms()
        late = not dma[i ^ 1].active() and stats[0] > 1
        sys.stdout.write("R\n")
        inp.readinto(hdr)
        if hdr[0] == 0:
            return 0
        k = 0
        while k < 2 * N:
            k += inp.readinto(mvs[i][k:])
        dma[i].config(read=bufs[i], write=0x50300010, count=N, ctrl=ctrl(i, True), trigger=False)
        stats[0] += 1; stats[1] = max(stats[1], time.ticks_diff(time.ticks_ms(), t0)); stats[2] += late
        return 1
    last = -1
    seen = [0, 0, time.ticks_ms()]
    def poll():
        nonlocal last
        v = (int(tt.uo_out.value) >> 2) & 0x3f
        if game:
            # the LEDs, and whether the tone has been sounding (edges in the last 30 ms)
            now = time.ticks_ms()
            if time.ticks_diff(now, seen[2]) >= 30:
                seen[1] = 1 if edges[0] - seen[0] >= 2 else 0
                seen[0] = edges[0]
                seen[2] = now
            v = (v & 0x1f) | (seen[1] << 5)
        if v != last:
            if last != -1:
                sys.stdout.write("E %%d\n" %% v)
            last = v
    micropython.kbd_intr(-1)
    try:
        if load(0) and load(1):
            sm.active(1)
            dma[0].active(1)
            tt.reset_project(False)
            poll()
            cur = 0
            while True:
                while dma[cur].active():
                    poll()
                    time.sleep_ms(3)
                if not load(cur):
                    break
                cur ^= 1
    finally:
        micropython.kbd_intr(3)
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
        if game:
            Pin(G("uo_out7"), Pin.IN).irq(handler=None)
        for n in ("ui_in0", "ui_in1", "ui_in2", "ui_in3", "ui_in4", "ui_in5", "ui_in6", "ui_in7"):
            Pin(G(n), Pin.IN)
    sys.stdout.write("S %%d %%d %%d\n" %% tuple(stats))
    sys.stdout.write("DONE\n")
''' % BLOCK


def release(ser, seconds=5.0):
    """Get the board out of the streaming loop, wherever it is.  It may be
    waiting for a block's header or in the middle of a block, with Ctrl-C
    switched off: zeros complete any block and then answer "stop".  Returns
    True once the board has said DONE."""
    ser.timeout = 0.05
    buf, t_end = b"", time.time() + seconds
    while time.time() < t_end:
        ser.write(bytes(64))
        buf += ser.read(256)
        if b"DONE" in buf:
            return True
    return False


def main():
    opt = dict((a[2:].split("=") + ["1"])[:2] for a in sys.argv[1:] if a.startswith("--"))
    port = opt.get("port") or "/dev/" + sorted(p for p in os.listdir("/dev") if p.startswith("cu.usbmodem"))[0]
    gain = float(opt.get("gain", 1.0))
    leds_mode = "leds" in opt
    game = "game" in opt
    bank = int(opt.get("bank", 0))
    if game:
        leds_mode = True
    TONES = {1: 310.0, 4: 209.0, 8: 252.0, 16: 415.0, 31: 110.0}       # by LED pattern

    def beep(pattern):
        """The game's tone for an LED pattern, on this computer's speaker."""
        f = TONES.get(pattern)
        if f is None or stream is None:
            return
        import sounddevice as sd
        n = np.arange(int(0.34 * 44100))
        w = 0.15 * np.sign(np.sin(2 * np.pi * f * n / 44100.0)) * np.minimum(1.0, (len(n) - n) / 800.0)
        try:
            sd.play(w.astype(np.float32), 44100)
        except Exception:
            pass
    rev = np.zeros(65536, dtype=np.uint16)
    v = np.arange(65536, dtype=np.uint32)
    for b in range(16):
        rev |= (((v >> b) & 1) << (15 - b)).astype(np.uint16)
    q = queue.Queue()
    stream = None
    if "file" in opt:
        clip = np.fromfile(opt["file"], dtype="<i2")
        for i in range(0, len(clip) - BLOCK + 1, BLOCK):
            q.put(clip[i:i + BLOCK].copy())
        q.put(None)
    else:
        import sounddevice as sd
        pend = [np.zeros(0, dtype=np.int16)]
        def cb(indata, frames, t, status):
            pend[0] = np.concatenate([pend[0], indata[:, 0]])
            while len(pend[0]) >= BLOCK:
                q.put(pend[0][:BLOCK].copy())
                pend[0] = pend[0][BLOCK:]
        stream = sd.InputStream(samplerate=16000, channels=1, dtype="int16", callback=cb)
    def connect():
        t = SerialTransport(port, baudrate=115200)
        try:
            t.enter_raw_repl()
        except Exception:
            # an earlier run was cut off and the board is still in its loop
            print("the board was still streaming from an earlier run: releasing it...", flush=True)
            release(t.serial)
            t.serial.write(b"\r\x03\x03")
            time.sleep(0.5)
            t.serial.timeout = None
            t.enter_raw_repl()
        return t
    t = connect()
    if "noreset" not in opt:
        # Start from a reset of the board's processor.  After a run that was
        # cut off, later runs have played at the wrong speed and heard nothing
        # until the board was reset; the cause is not known, so every session
        # starts clean.
        print("resetting the board...", flush=True)
        t.exec_raw_no_follow("import machine\nmachine.reset()\n")
        try:
            t.close()
        except Exception:
            pass
        time.sleep(1.5)
        t_end = time.time() + 20
        while time.time() < t_end and not os.path.exists(port):
            time.sleep(0.2)
        time.sleep(2.5)
        t = connect()
    t.exec_raw_no_follow(BOARD + "\nrun(%d, %d, %d, %d)\n" % (0 if leds_mode else 1, int(opt.get("chipgain", 0)), int(game), bank))
    ser = t.serial
    print("loading the design...", flush=True)
    line, started, stop, peak, leds, sent = b"", False, False, 0.0, 0, 0
    try:
        while True:
            c = ser.read(1)
            if not c:
                continue
            if c != b"\n":
                line += c
                continue
            text, line = line.strip(), b""
            if text == b"R":
                if not started:
                    started = True
                    if stream:
                        stream.start()
                    print('the game: say "on" to start, then say the colors back (red, blue, yellow, white); "off" stops.  Ctrl-C quits.' if game
                          else "listening: say red, green, blue, yellow, white, on or off.  Ctrl-C stops.", flush=True)
                blk = None
                if not stop:
                    while stream and q.qsize() > 6:   # the board is a little slower than the microphone: drop what is stale
                        q.get()
                    try:
                        blk = q.get(timeout=2.0)
                    except queue.Empty:
                        blk = np.zeros(BLOCK, dtype=np.int16)
                if blk is None or stop:
                    ser.write(b"\x00")
                    continue
                x = np.clip(blk.astype(np.float64) * gain, -32768, 32767).astype(np.int16)
                peak = max(peak * 0.9, float(np.abs(x).max()))
                sent += 1
                ser.write(b"\x01" + rev[x.view(np.uint16)].astype("<u2").tobytes())
                if stream and sent % 4 == 0:
                    db = 20 * np.log10(max(peak, 1.0) / 32768.0)
                    sys.stdout.write("\r  level %5.0f dB %-30s" % (db, "#" * int(max(0, (db + 60) / 2))))
                    sys.stdout.flush()
            elif text.startswith(b"E "):
                v = int(text[2:])
                stamp = "%6.1f s" % (sent * BLOCK / 16000.0)
                if game:
                    new, sounding = v & 31, (v >> 5) & 1
                    names = [n for i, n in enumerate(("red", "green", "blue", "yellow", "white")) if new >> i & 1]
                    if sounding and new == 31:
                        what = "WRONG: game over"
                    elif sounding and names:
                        what = "shows  " + names[0].upper()
                    elif len(names) == 1:
                        what = "heard  " + names[0]
                    elif names:
                        what = "LEDs %s (the score, in binary: %d)" % (", ".join(names), new)
                    else:
                        what = None
                    if sounding and new != leds and "nobeep" not in opt:
                        beep(new)
                    if what:
                        print("\r%s  %-50s" % (stamp, what), flush=True)
                    leds = new
                elif leds_mode:
                    new = v & 31
                    names = [n for i, n in enumerate(("red", "green", "blue", "yellow", "white")) if new >> i & 1]
                    print("\r%s  LEDs: %-40s" % (stamp, ", ".join(names) or "all off"), flush=True)
                    leds = new
                else:
                    k = v & 15
                    print("\r%s  heard: %-40s" % (stamp, CLASSES[k].upper() if k < len(CLASSES) else "class %d" % k), flush=True)
            elif text.startswith(b"S "):
                n, slow, late = [int(w) for w in text.split()[1:]]
                print("\r%d blocks of %d ms; slowest refill %d ms; %d refills came too late" % (n, BLOCK // 16, slow, late), flush=True)
            elif text == b"DONE":
                break
            elif b"Traceback" in text or b"Error" in text:
                print(text.decode(errors="replace"))
                print(ser.read(1500).decode(errors="replace"))
                break
            # a KeyboardInterrupt lands in the except below
    except KeyboardInterrupt:
        stop = True
        print("\nstopping...", flush=True)
        if not release(ser):
            print("the board did not answer; the next run will release it", flush=True)
    finally:
        try:
            ser.write(b"\r\x03\x02")       # back to the ordinary prompt, without waiting for an answer
            ser.flush()
            t.close()
        except Exception:
            pass
        sys.stdout.flush()
        # Leave without waiting for the audio library: stopping its stream
        # from here has hung, with the serial port still held.
        os._exit(0)


if __name__ == "__main__":
    main()
