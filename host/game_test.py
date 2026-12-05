#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""game_test.py [WEIGHTS.npz] [--port=/dev/cu.usbmodem...] [--rounds=5] [--seed=1] [--pixels]

The memory game on the FPGA, played by this script instead of a person.  It
streams sound to the board as host/live.py does, watches the five LEDs and
the tone, and answers with words from the test set:

  1. says "on", and checks that a sequence is shown
  2. says each round's colors back, for --rounds rounds, one at a time: the
     next when the LED of the one before has flashed; a word the design did
     not hear (no flash) is said again, as a player would
  3. then says a wrong color, and checks the buzz and the score
  4. says "on" while the score shows (a new game must start), then "off"
     (the running light must come back)

--pixels: for a flash image with the WS2812 pixels and the echo tone on
(configuration 10).  uo_out[2] is then the pixels' data, not the red LED, so
red is known by its tone sounding with none of the other three LEDs lit.

The flash must hold the weights in bank 0 and the board the bitstream: run
host/fpga_test.py once first."""
import os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, ".."))
sys.path.insert(0, here)
import numpy as np
from mpremote.transport_serial import SerialTransport
from tv import frontend, hw, data
import live

BLOCK = live.BLOCK
LED = {"red": 1, "blue": 4, "yellow": 8, "white": 16}
NAME = dict((v, k) for k, v in LED.items())


def pick_clips(layers, rng):
    """For each word, a test clip that the reference model accepts as that
    word (and as nothing else) when it is heard alone."""
    d = np.load(os.path.join(data.CACHE, "audio_test.npz"))
    clips = {}
    for word in ("on", "off", "red", "blue", "yellow", "white"):
        c = data.CLASSES.index(word)
        for i in rng.permutation(np.flatnonzero(d["label"] == c))[:60]:
            clip = d["audio"][i].astype(np.float64)
            clip = clip * (8000.0 / max(1.0, np.abs(clip).max()))
            a = rng.standard_normal(8000 + 16000 + 12000) * 20
            a[8000:24000] += clip
            x = np.clip(np.round(a), -32768, 32767).astype(np.int64)
            ref = hw.Stream(layers)
            for fr in frontend.features(x[None, :])[0]:
                ref.frame(fr)
            if [it[2] for it in ref.log if it[0] == "S" and it[2]] == [c]:
                clips[word] = np.clip(np.round(clip), -32768, 32767).astype(np.int16)
                break
        else:
            sys.exit("no test clip of '%s' that the reference accepts alone" % word)
    return clips


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opt = dict((a[2:].split("=") + ["1"])[:2] for a in sys.argv[1:] if a.startswith("--"))
    weights = args[0] if args else os.path.join(here, "..", "runs", "s64-multi", "weights.npz")
    port = opt.get("port") or "/dev/" + sorted(p for p in os.listdir("/dev") if p.startswith("cu.usbmodem"))[0]
    rounds = int(opt.get("rounds", 5))
    pixels = "pixels" in opt
    rng = np.random.default_rng(int(opt.get("seed", 1)))
    clips = pick_clips(hw.load_layers(weights), rng)

    rev = np.zeros(65536, dtype=np.uint16)
    v = np.arange(65536, dtype=np.uint32)
    for b in range(16):
        rev |= (((v >> b) & 1) << (15 - b)).astype(np.uint16)

    # ---- the board: reset it, then the streaming loop of live.py in game mode ----
    def connect():
        t = SerialTransport(port, baudrate=115200)
        try:
            t.enter_raw_repl()
        except Exception:
            live.release(t.serial)
            t.serial.write(b"\r\x03\x03")
            time.sleep(0.5)
            t.serial.timeout = None
            t.enter_raw_repl()
        return t
    t = connect()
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
    t.exec_raw_no_follow(live.BOARD + "\nrun(0, 0, 1, 0)\n")
    ser = t.serial

    # ---- the player ----
    pending = np.zeros(0, dtype=np.int16)        # sound still to send
    sent = [0]
    now = lambda: sent[0] * BLOCK / 16000.0      # the time, in sound sent
    log = lambda s: print("%6.1f s  %s" % (now(), s), flush=True)

    def say(words, lead=0.3):
        nonlocal pending
        parts = [pending, np.zeros(int(lead * 16000), dtype=np.int16)]
        for w in words:
            parts += [clips[w], np.zeros(6400, dtype=np.int16)]
        pending = np.concatenate(parts)
        log("says   " + " ".join(words))

    phase = "start"          # start, watch, answer, wrong, lost, again, off, done
    shown, last_show, echoes, t_mark = [], 0.0, 0, 0.0
    prev_seq, done_rounds, retries, problems = [], 0, 0, []
    idle_leds, score_seen, games, again = set(), None, [], 0
    leds, snd = 0, 0
    line, ok = b"", False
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
                # ---- what the player does next, by the clock ----
                quiet = len(pending) == 0
                if phase == "start" and now() > 1.5:
                    say(["on"]); phase = "watch"; t_mark = now()
                elif phase in ("watch", "again") and shown and now() - last_show > 1.2:
                    seq = [NAME[p] for p in shown]
                    log("shown  " + " ".join(seq))
                    if phase == "again":
                        games.append(seq)
                        say(["off"]); phase = "off"; t_mark = now(); idle_leds = set()
                    else:
                        if len(seq) != done_rounds + 1 or seq[:len(prev_seq)] != prev_seq:
                            problems.append("round %d showed %s after %s" % (done_rounds + 1, seq, prev_seq))
                        prev_seq, shown = seq, []
                        if done_rounds == 0:
                            games.append(seq)
                        if done_rounds == rounds:
                            wrong = [w for w in LED if w != seq[0]][0]
                            say([wrong]); phase = "wrong"; t_mark = now()
                        else:
                            echoes = 0
                            say(seq[:1]); phase = "answer"     # one color at a time: the next when this one's LED has flashed
                elif phase in ("watch", "again") and not shown and quiet and now() - t_mark > 6.0:
                    retries += 1
                    if retries > 6:
                        problems.append("no sequence shown after 'on'"); break
                    say(["on"]); t_mark = now()
                elif phase == "answer" and quiet and now() - t_mark > 1.5 and echoes < len(prev_seq):
                    retries += 1; again += 1
                    if retries > 12:
                        problems.append("the design stopped hearing the words"); break
                    say(prev_seq[echoes:echoes + 1])
                elif phase == "wrong" and quiet and now() - t_mark > 4.0:
                    problems.append("no buzz after a wrong color"); break
                elif phase == "lost" and now() - t_mark > 1.8:
                    # the buzz lasts a second; what the LEDs show after it is the score
                    score_seen = leds
                    log("score  %s (LEDs in binary)" % score_seen)
                    if score_seen != (done_rounds & 30 if pixels else done_rounds):
                        problems.append("score %s after %d rounds" % (score_seen, done_rounds))
                    shown = []
                    say(["on"]); phase = "again"; t_mark = now()
                elif phase == "off" and now() - t_mark > 4.0:
                    log("after 'off': LEDs seen %s, tone %s" % (sorted(idle_leds), "heard" if snd else "silent"))
                    if idle_leds - {0} != ({4, 8, 16} if pixels else {1, 4, 8, 16}):
                        problems.append("no running light after 'off'")
                    ok = True
                    phase = "done"
                if phase == "done":
                    ser.write(b"\x00")
                    continue
                if len(pending) >= BLOCK:
                    blk, pending = pending[:BLOCK], pending[BLOCK:]
                else:
                    blk, pending = np.concatenate([pending, np.zeros(BLOCK - len(pending), dtype=np.int16)]), pending[:0]
                    if phase == "answer" and not quiet:
                        t_mark = now()
                x = np.clip(blk + np.round(rng.standard_normal(BLOCK) * 20), -32768, 32767).astype(np.int16)
                sent[0] += 1
                ser.write(b"\x01" + rev[x.view(np.uint16)].astype("<u2").tobytes())
            elif text.startswith(b"E "):
                v = int(text[2:])
                new, s = v & 31, (v >> 5) & 1
                if "trace" in opt:
                    log("  event: LEDs %s tone %d" % (format(v & 31, "05b"), (v >> 5) & 1))
                if pixels:
                    # the red LED's pin carries the pixels' data: red is a tone
                    # that starts (or goes on) with no other LED lit
                    new &= 30
                    # (but not the moment after another color's tone, before that tone is seen to stop)
                    if s and new == 0 and not (snd == 1 and leds not in (0, 1)):
                        new = 1
                if pixels and phase == "answer" and new in NAME and new != leds:
                    echo = True              # (with the echo tone, a heard color has its tone too)
                elif pixels and phase == "answer":
                    echo = False
                else:
                    echo = new in NAME and new != leds and not s and phase == "answer"
                if pixels and (phase == "answer" and not echo or phase == "watch" and now() - t_mark < 0.4):
                    pass                     # the echo tone of an answer: not a color being shown
                elif not echo and s and new in NAME and (new, s) != (leds, snd) and phase in ("watch", "again", "answer"):
                    # a color of the sequence (with its tone)
                    if phase == "answer":
                        problems.append("a color shown while answering")
                    shown.append(new); last_show = now()
                elif echo:
                    # the LED of a color that was heard
                    echoes += 1
                    log("heard  %s (%d of %d)" % (NAME[new], echoes, len(prev_seq)))
                    if echoes < len(prev_seq):
                        say(prev_seq[echoes:echoes + 1])
                    if echoes == len(prev_seq):
                        done_rounds += 1
                        log("round %d done" % done_rounds)
                        phase = "watch"; t_mark = now(); shown = []; retries = 0
                elif (new == 31 or (pixels and new == 30)) and s:
                    if phase == "wrong":
                        log("buzz   all five LEDs and the tone: game over, as it should be")
                        phase = "lost"; t_mark = now()
                    elif phase != "lost":
                        problems.append("game over in phase '%s' (a word was mistaken for another)" % phase); break
                if phase == "off" and now() - t_mark > 1.5:
                    idle_leds.add(new)
                leds, snd = new, s
            elif text == b"DONE":
                break
            elif b"Traceback" in text or b"Error" in text:
                print(text.decode(errors="replace"))
                print(ser.read(1500).decode(errors="replace"))
                problems.append("the board script failed")
                break
    except KeyboardInterrupt:
        problems.append("interrupted")
    live.release(ser)
    try:
        ser.write(b"\r\x03\x02")
        ser.flush()
        t.close()
    except Exception:
        pass
    if len(games) == 2:
        print("first colors of the two games: %s, %s" % (games[0][0], games[1][0]))
    print("rounds completed: %d; words said again because they were not heard: %d" % (done_rounds, again))
    if problems or not ok:
        print("FAILED: " + "; ".join(problems or ["did not finish"]))
        sys.exit(1)
    print("PASSED: sequence shown and extended each round, answers accepted, wrong color ends the game with the score, 'on' restarts, 'off' stops")


if __name__ == "__main__":
    main()
