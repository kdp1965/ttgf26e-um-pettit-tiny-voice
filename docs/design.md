# Tiny Voice: design notes

Tiny Voice listens to an I2S microphone and reports which of a small set of words it heard.
This document describes how it works, from the microphone pin to the LED, and how the
network that runs on it is trained and checked. The short version for the Tiny Tapeout
datasheet is in [info.md](info.md).

- [System](#system)
- [Front end](#front-end)
- [Network engine](#network-engine)
- [Decision](#decision)
- [Memory map](#memory-map)
- [Flash image](#flash-image)
- [Clocks and time budget](#clocks-and-time-budget)
- [Training](#training)
- [Verification](#verification)
- [Physical design](#physical-design)
- [Limits and open items](#limits-and-open-items)
- [Repository map](#repository-map)

## System

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="tv_system_dark.png">
  <source media="(prefers-color-scheme: light)" srcset="tv_system.png">
  <img alt="System block diagram" src="tv_system.png" width="900">
</picture>

Three blocks do the work, and two memories serve them.

| Block | What it does | Source |
|---|---|---|
| Front end | Drives the microphone, filters each sample into 16 bands, and every 20 ms writes one level per band | `src/tv_frontend.v` |
| Network engine | Every 20 ms runs the layers that have new input, reading weights from the flash and activations from the RAM | `src/tv_engine.v` |
| Decision | Keeps a running score per class and accepts a word when it clears a threshold | in `src/tv_engine.v` |
| RAM | 1,024 bytes: one 1024 x 8 SRAM macro (Open Circuit Design's 3.3 V library) | `src/tv_ram.v` |
| Flash reader | Turns a QSPI flash into a stream of bytes from a given address | `src/tv_flash.v` |

Everything is integer arithmetic. The same arithmetic is written in Python (`tv/frontend.py`,
`tv/hw.py`), and the RTL is checked against it value for value.

### Pins

| Pin | Direction | Use |
|---|---|---|
| `ui_in[0]` | in | microphone data (I2S SD) |
| `ui_in[1]` | in | enable for `uo_out[7]`: the pin is low unless this is high |
| `ui_in[3:2]` | in | microphone gain: 0 x1, 1 x4, 2 x16, 3 x64 |
| `ui_in[4]` | in | game mode: the LEDs and `uo_out[7]` belong to the memory game |
| `ui_in[5]` | in | debug stream: `uo_out[7]` is a 115200 baud serial output |
| `ui_in[7:6]` | in | weight bank: which 64 KB of the flash holds the header and weights |
| `uo_out[0]` | out | microphone SCK, clk/16 = 1.024 MHz |
| `uo_out[1]` | out | microphone WS, clk/1024 = 16 kHz |
| `uo_out[6:2]` | out | five LEDs; or the class number on `[5:2]` and "there has been one" on `[6]` |
| `uo_out[7]` | out | changes level every time a word is accepted; the tone in game mode; the debug stream when that is on |
| `uio[0]`, `uio[3]` | out | flash CS and SCK |
| `uio[1]`, `uio[2]`, `uio[4]`, `uio[5]` | in/out | flash D0 to D3 |
| `uio[6]`, `uio[7]` | out | held high: the RAM selects of the Tiny Tapeout QSPI PMOD |

## Front end

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="tv_frontend_dark.png">
  <source media="(prefers-color-scheme: light)" srcset="tv_frontend.png">
  <img alt="Front end block diagram" src="tv_frontend.png" width="900">
</picture>

**Sampling.** A 10-bit counter `ph` counts the 1,024 clocks of one sample. SCK is bit 3 of it
and WS is bit 9, so a sample is 64 SCK periods. The microphone sends its word MSB first from
the second SCK period after WS falls.

**Gain.** `ui_in[3:2]` chooses which 16 of the word's 24 bits are the sample: the top 16
(x1), or the 16 that start 2, 4 or 6 bits lower (x4, x16, x64), limited to the 16-bit range.
The MSM261S4030H0 gives -26 dBFS at 94 dB SPL, so speech at arm's length peaks near -40 to
-50 dBFS, and the network hears best with word peaks above about -36 dBFS: 75% of test
words at -30 dBFS, 65% at -42, 51% at -48, 32% at -54.

**Filtering.** For each of the 16 bands, one step of a two-pole band-pass filter:

```
d    = (x[n] - x[n-2]) << 4                          zeros at 0 Hz and 8 kHz
y[n] = (B0*d + A1*y[n-1] + A2*y[n-2] + 2^13) >> 14     coefficients in Q14
acc += |y[n]| >> 4
```

The band centres are spaced evenly on the mel scale from 200 Hz to 6 kHz, and each band is as
wide as the distance between its neighbours' centres.

| Band | Centre (Hz) | B0 | A1 | A2 | Band | Centre (Hz) | B0 | A1 | A2 |
|---|---|---|---|---|---|---|---|---|---|
| 0 | 200 | 380 | 31901 | -15625 | 8 | 1926 | 1059 | 22244 | -14266 |
| 1 | 329 | 432 | 31626 | -15519 | 9 | 2302 | 1199 | 18729 | -13986 |
| 2 | 476 | 492 | 31214 | -15399 | 10 | 2731 | 1355 | 14304 | -13673 |
| 3 | 645 | 561 | 30619 | -15263 | 11 | 3223 | 1530 | 8880 | -13324 |
| 4 | 837 | 638 | 29782 | -15109 | 12 | 3784 | 1725 | 2462 | -12935 |
| 5 | 1057 | 725 | 28627 | -14934 | 13 | 4427 | 1940 | -4773 | -12504 |
| 6 | 1309 | 823 | 27062 | -14738 | 14 | 5161 | 2177 | -12360 | -12030 |
| 7 | 1597 | 934 | 24977 | -14516 | 15 | 6000 | 2437 | -19420 | -11509 |

**One multiplier, in small steps.** The three products of a filter step are each built in four
clocks, four bits of the coefficient at a time from the top: `p = 16*p + a*digit`. That keeps
the multiplier at 22 x 5 bits and its path short.

**State in the RAM.** The 16 bands' state is not held in registers. Each band has 9 bytes in
the shared RAM: two filter values A and B (3 bytes each) and the level sum (3 bytes). Every
sample, for each band in turn, the front end reads the 9 bytes, computes, and writes back the
new filter value over the *older* of A and B (one bit, `par`, says which that is) and the sum.
So the two values swap roles each sample and nothing has to be copied.

**Levels.** Every 320 samples (20 ms) the sum of each band becomes one byte:

```
level = 8 * (position of the leading one of acc) + (the next three bits) - 48,  limited to 0..255
```

which is log2 in steps of 1/8 octave. The 16 bytes go straight into the RAM where the
network's first layer reads its input, and the sums are cleared.

## Network engine

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="tv_network_dark.png">
  <source media="(prefers-color-scheme: light)" srcset="tv_network.png">
  <img alt="Network block diagram" src="tv_network.png" width="900">
</picture>

Five layers of 1-D convolution over time (kernel 3, 64 channels, ReLU) and a linear layer.
Three of the layers have stride 2, so the later layers run less often.

| Layer | In -> out | Kernel | Stride | Runs | Weight and bias bytes |
|---|---|---|---|---|---|
| 1 | 16 -> 64 | 3 | 1 | every frame, 50 per second | 3,200 |
| 2 | 64 -> 64 | 3 | 2 | 25 per second | 12,416 |
| 3 | 64 -> 64 | 3 | 1 | 25 per second | 12,416 |
| 4 | 64 -> 64 | 3 | 2 | 12.5 per second | 12,416 |
| 5 | 64 -> 64 | 3 | 2 | 6.25 per second | 12,416 |
| Linear | 64 -> classes (9 here) | 1 | 1 | 6.25 per second | 594 |

Every output of every layer is the same computation:

```
acc = b + sum over the kernel taps and input channels of (w * a)
out = min(255, max(0, acc >> 6))          hidden layers
score = acc                                the linear layer
```

with `w` a signed 8-bit weight, `a` an unsigned 8-bit activation and `b` a signed 16-bit bias.

**A layer is computed one column at a time.** When a layer's input has a new column, the
engine computes that layer's new output column: 64 outputs, each a sum over the last three
input columns. A layer with stride 2 does this for every second input column. The chain
stops at the first layer that has nothing new, so most frames run only layer 1.

**Weights are streamed.** For the layer in hand the engine starts one flash read at that
layer's address and then takes a byte every four clocks without stopping: for each output,
the bias (two bytes) and then the weights in exactly the order they are used. The flash is
never asked for a byte twice within a layer.

**Activations come from the RAM.** Each layer keeps the last three columns of its input as a
ring of three slots; `wp` is the slot the next column is written to, which is also the oldest
one once it has been advanced. The engine reads one activation per weight, in the clock just
before the weight byte arrives, and registers both before the multiply-accumulate.

**Sharing the RAM.** The RAM has one port. The engine needs it for one clock in every four (a
read just before each flash byte) and occasionally to write an output; the front end takes
any other clock, waiting for a grant. The engine always wins, and neither ever has to wait
for long: the front end needs at most 16 accesses per band.

## Decision

Each class has a running score, updated every time the linear layer runs (6.25 times a second):

```
s[c] = s[c] - (s[c] >> 2) + score[c]
```

which is a leaky sum over roughly the last four columns, about 0.6 seconds.

Class 0 is "silence" and class 1 is "unknown word"; classes 2 and up are the words. With
`margin = (best word score) - max(s[0], s[1])`:

- a word is **accepted** when `margin > threshold` (the best word's own threshold if the
  flash gives it one, else the header's), if the detector is armed or the best word is a
  different one from the last word accepted;
- accepting disarms the detector;
- the detector is **re-armed** when `margin <= 0`.

So a word is reported once per utterance, and a different word can follow immediately. The
second condition matters: without it, words a second apart were mostly lost, because the
score had not fallen back in between.

Accepting a word does three things: `uo_out[7]` changes level, the class number is latched
(visible on `uo_out[5:2]` if the flash asks for the class view), and the LEDs change as the flash header says
for that class.

## The memory game, the debug stream and the weight banks

Three things added around the recognizer, none of which changes what it computes.

### The memory game (`tv_game.v`, `ui_in[4]` high)

The chip shows a sequence of colors, one LED and one tone at a time, and the player says the
sequence back. Each round the sequence is one color longer, up to 99.

- Idle, a light runs round the four game colors: red (`uo_out[2]`), blue (`[4]`), yellow
  (`[5]`), white (`[6]`). Green is not in the game.
- Say "on" to start. `uo_out[7]` is the tone, a square wave for a piezo buzzer or a small
  amplifier (red 310 Hz, blue 209 Hz, yellow 252 Hz, white 415 Hz).
- The same color can come twice in a row.
- After the sequence there is 0.6 s of silence; then say the colors. The LED of each color
  that was heard flashes for 0.3 s, and the next sequence starts a second after the last
  one. **Wait for the flash before saying the next color**: a word the
  chip did not hear costs nothing and can be said again, but if it misses one and hears the
  next, that next one is the wrong color.
- A wrong color ends the game: a 110 Hz buzz with all five LEDs blinking, then the number of
  rounds completed on the LEDs in binary (31 at most) for three seconds. "On" starts a new game; "off"
  stops one at any time.

The game reads the LED actions in the flash header, not the words, so other word sets play
it too: a class that turns on exactly one of LEDs 0, 2, 3, 4 is a color, one that shows all
five is "start", one that shows none is "stop".

The sequence is not stored. A 32-bit LFSR (x^32 + x^22 + x^2 + x + 1) runs all the time and
is stirred every clock by the low bit of the network's accumulator and by the microphone's
data bit; its value when "on" is heard is the game's seed, and the sequence is replayed from
the seed, eight LFSR steps per color, both to show it and to check the answers. The same
color can come twice in a row; the recognizer accepts a repeated word only after a pause,
which waiting for the LED's flash gives it. Tones sound only while the chip shows the sequence and at the end
of a game, so the microphone never hears them while the chip listens.

### A board of its own: display and pixels (`tv_display.v`, `tv_pixels.v`, flash header byte 4)

With the standard QSPI PMOD the pins are as in the tables above. Four bits in the flash
header change things for a board made for this design. They are off unless the byte has `Ah`
in its high half, so an erased flash or an older image changes nothing.

| Bit | What changes |
|---|---|
| 0 | `uio[6]` and `uio[7]` become I2C SCL and SDA (open drain, 100 kHz) to an HT16K33 with four 14-segment characters at address 70h, such as Adafruit's alphanumeric backpack |
| 1 | `uo_out[2]` becomes the data line of five WS2812 pixels |
| 2 | the debug stream moves to `uo_out[3]`, so `uo_out[7]` keeps the strobe or the game's tone |
| 3 | in the game, a color the player says right sounds its tone for 0.3 s, as the game with buttons does (off, the chip is silent while it listens, so the microphone never hears the buzzer over the next word) |

**Do not set bit 0 with the standard QSPI PMOD.** Its two RAM chips are selected by
`uio[6]` and `uio[7]`, and they disturb the flash when those pins move.

**The display** shows the word just heard. The words' spellings are in the flash, at FF00h,
already as segment patterns, so the chip has no font and any word set brings its own labels.
A word longer than four characters scrolls: it rests 0.8 s, moves a character every 0.3 s,
rests at its end and starts again. In game mode the display shows the best score since reset
on the left, with a decimal point, and the current game's score on the right.

**The pixels** show the five LEDs, pixel n for LED n, each in the color the header gives it:
with the color words red, green, blue, yellow and white. The header also has the level of
red, green and blue, which sets the brightness and corrects the balance between the three.
`tv/hw.py` takes one brightness and a percentage per color:
`flash_image(layers, config=3, brightness=40, balance=(100, 60, 80))`. WS2812 pixels on 5 V
need a level shifter on the data line; from 3.3 V they do not.

**Seven pixels** (header byte 15, bit 0) are for a board with the pixels round three of its
sides, the four corners being pixels 0, 2, 4 and 6:

- *In the game* the four colors are on the corners: red on pixel 0, yellow on 2, blue on 4,
  white on 6, and the waiting light runs round them in that order.
  At the end of a game all seven blink (the three
  that are not corners in red) with the buzz.
- *Otherwise the words paint.* Every accepted word that has a color puts that color on the
  next pixel: the first word on pixel 0, the next on pixel 1, and after the seventh the
  first again. The same color can be used as often as you like. "Off" (any word whose
  action is to show no LEDs) makes all seven dark and starts again at pixel 0. The colors
  are in the flash, three bytes a word at FE80h, so a new word set brings its own:
  `flash_image(layers, seven=True, colours=[...])`.

The display's I2C side only writes and never looks at the acknowledge bit. Every frame it
sends one of four transactions in turn (oscillator on, display on, brightness, the four
characters), so a display plugged in at any time is right within 80 ms. The label is read
from the flash by the engine when a word is accepted, after the LED action, and kept in 120
registers. The pixels are sent every frame: 120 bits of 20 clocks each (1.22 us), high for
5 clocks (305 ns) for a 0 and 13 (793 ns) for a 1, then low until the next frame.

### Automatic gain (flash header byte 13)

With the gain on the pins, the right setting depends on how far away the speaker is: any
one setting works over about 25 dB and fails outside it. The automatic gain chooses among
seven settings, x1 to x64 in steps of two, by itself:

- a 2 ms block with a sample at or above 3/4 of full scale takes the gain one step down at
  once, so loud speech is turned down within milliseconds;
- two seconds of blocks with no sample at or above 1/8 of full scale take it one step up
  (the time can be 0.5, 1, 2 or 4 s).

Measured with the reference model on 280 test-set words at each level, one every 1.2 s
(`tools/agc_test.py`):

| Word peaks | Best of the four pin settings | Pins at x1 | Pins at x64 | Automatic (2 s) |
|---|---|---|---|---|
| -6 dBFS | 69% | 69% | 21% | 69% |
| -18 dBFS | 74% | 68% | 38% | 73% |
| -30 dBFS | 75% | 68% | 69% | 74% |
| -42 dBFS | 74% | 54% | 74% | 71% |
| -54 dBFS | 66% | 31% | 66% | 63% |

It is off unless the flash turns it on: `flash_image(layers, agc=dict(release=1000, gmax=6))`,
or `python -m tv.hw ... --agc`.

### A threshold per word (flash, FEC0h)

One threshold for all words is a compromise: some words score high and could have a higher
bar, others score low and are missed. Each word can have its own threshold in the flash;
the chip reads the best word's when it decides. On sequences of the seven words with other
words among them, by test-set speakers (`tools/threshold_test.py`; thresholds chosen on
dev-set speakers):

| | Heard | False accepts in 600 words |
|---|---|---|
| One threshold, 6144 (as shipped) | 72% | 13 |
| One threshold, 4608 | 75% | 23 |
| A threshold per word | 80% | 24 |

So at the same number of false accepts, five points more words are heard; the weakest word,
"red", goes from 60% to 70%. The values are in `tv/hw.py` (`COLOUR_THRESHOLDS`); they are
used with `--perword`, and can be tuned again once there are recordings from the real
microphone.

### The microphone's timing (flash header byte 3, high half; byte 15, bits 6..3)

Unless the flash says otherwise the chip expects standard I2S: the word in the left half of
the WS period, its top bit in the second SCK period, each bit taken at the last clock before
SCK rises. Three settings cover a microphone, or a board, that differs:

| Setting | Range | For |
|---|---|---|
| Where the word starts | four SCK periods earlier to three later | a microphone whose top bit is not where I2S puts it (one earlier is "left justified") |
| At which clock of the SCK period a bit is taken | any of the 16 | data that settles late: a slow output, a level shifter, a long wire |
| Left or right half of the WS period | | a microphone whose L/R pin is tied the other way |

`flash_image(layers, mic=dict(start=1, phase=7, right=False))` are the values the chip uses
unasked. A start that is one too late only halves the sound, which the gain absorbs; one
too early loses the sign bit, and loud sound becomes garbage, so that is the setting to try
first if a microphone gives nonsense.

### A tone for every word (header byte 15, bit 1)

Outside the game `uo_out[7]` changes level once per accepted word, which is a strobe for
logic but a click through an amplifier. With this bit the pin sounds a tone for 0.2 s for
every accepted word instead, and each class has its own pitch (421 Hz for the first word,
class 2, rising to 640 Hz for class 15), so the words can be told apart by ear. In the game
the pin carries the game's tones as before.

### Programs: a word can start a little show (header byte 15, bit 7)

Outside the game, and if this bit is set, accepting a word can also start a **program**: a
list of commands in the flash, between the weights and the tables, that sets pixels and
LEDs, sounds tones and waits. So a word set can have words like "dance", "sweep" or
"twinkle" that do more than light an LED. A table at FE40h has four bytes per class: the
program's address (low byte first, within the bank's 64 KB), and 01h if the word has a
program (anything else, such as an erased flash: none). Every command is four bytes:

| Bytes | Command | What it does |
|---|---|---|
| `00 -- -- --` | END | the program is over |
| `01 nn -- --` | LOOP | go back to the program's start, nn times in all (FFh: until another word is heard) |
| `02 aa -- --` | LEDS | do `aa` to the five LEDs, exactly as a class's action byte does |
| `40+p rr gg bb` | SET | pixel p (0 to 6, or 7 for all of them) becomes this color |
| `80 dd hh --` | TONE | a tone on `uo_out[7]` for dd frames (20 ms each), half period hh x 128 clocks, which is 64000 / hh Hz (251 Hz to 64 kHz; hh = 0 is silence). The program goes on while it sounds |
| `C0 dd -- --` | DELAY | the next command comes dd frames later |

Commands are taken at the start of a frame, before the network runs, one after the other
until a DELAY or the end, so several pixels can change in the same frame; 16 at most per
frame, so that nothing in the flash can hold the network up (a seventeenth simply waits for
the next frame). The pixels are sent after the frame's commands, so no pixel is caught half
way through a change. Any accepted word stops the program that is running and its tone, and
then does what that word does, which may be another program.

SET writes the same seven pixels that the color words paint, so the pixels have to be
seven and not in the game (header byte 15, bit 0, and bit 1 of byte 4); the colors are sent
as they are, not scaled by the header's levels. With this bit set `uo_out[7]` is a tone
output, low when nothing sounds, whether or not every word has a tone of its own. The chip
goes on listening while a program runs, and it hears its own tones if the speaker is near
the microphone: keep them short, or the word's threshold high.

`tv/hw.py` makes the bytes (`program_bytes`, and `flash_image(..., programs=[...])` puts
them in the image); `hw.demo_programs()` has a sweep, a twinkle, a tune and a falling scale
for four of the color words, and `host/fpga_test.py --programs --seven --cfg=2` runs them on
the FPGA and compares every pixel with the model.

### A decision every 80 ms (flash header byte 13, bit 6)

The last convolution layer normally runs for every second column of its input, which gives
a set of scores, and a decision, every 160 ms. With this bit it runs for every column: the
same weights then give a decision every 80 ms. The busiest frame comes twice as often but is
no longer, and the RAM use is the same. On 420 test-set words with other words among them,
with thresholds per word chosen for each rate (`tools/rate_test.py`, `tools/rate_perword.py`):

| False accepts | Every 160 ms | Every 80 ms |
|---|---|---|
| 22 | 74% | 77% |
| about 30 | 78% | 80% |
| 43 | 81% | 85% |

The thresholds for this rate are larger (`COLOUR_THRESHOLDS_FAST` in `tv/hw.py`): the
running score takes in twice as many columns per second.

### The RAM on the pins (`tv_ramtest.v`, flash header byte 14 = 5Ah)

The chip tests its RAM by itself after every reset, and says only whether, where first and
in which bits it failed. For anything more, a flash image with 5Ah in header byte 14 turns
the chip into a RAM tester: 160 ms after reset everything else stops, until the next reset,
and the pins are:

| Pin | Meaning |
|---|---|
| `ui_in[7:0]` | a byte: an address half or data, as the strobes say |
| `uio[2]` | strobe, active high: latches `ui_in[7:0]` as the low 8 bits of the address |
| `uio[4]` | strobe, active high: latches `ui_in[1:0]` as the high 2 bits of the address |
| `uio[1]` | strobe, active high: writes `ui_in[7:0]` to the RAM at the latched address |
| `uo_out[7:0]` | what the RAM returned for the last read |

The chip keeps a 10-bit address register, and the three `uio` pins are strobes that say
what to do with the byte on `ui_in`. To write: put the address's low byte on `ui_in` and
pulse `uio[2]`, put its high 2 bits on `ui_in` and pulse `uio[4]`, put the data on `ui_in`
and pulse `uio[1]`. To read: set the address the same way and look at `uo_out`.

The strobes are levels, not edges: while one is high its operation is repeated every clock,
so the byte must be steady for as long as the strobe is high (what is kept is what was there
when it went low). The pins go through two registers, so they need not be timed against the
clock; a read's data is on `uo_out` four clocks after the address was latched or the strobe
went low.

One strobe at a time; with none high, or more than one, the RAM is read at the latched
address every clock. So the pins can be changed one at a time, by hand or by a slow script,
in any order. `uio[0]`, `uio[6]` and `uio[7]` stay high, so a flash and RAM chips on the PMOD stay
deselected. Do not drive `uio[1]`, `uio[2]` or `uio[4]` before the mode is entered: until
then they are the flash's data pins.

Keeping this image in a bank of its own (`ui_in[7:6]` chooses the bank while the header is
read) leaves the ordinary image untouched: `host/ram_test.py` puts it in bank 3 and runs
a write and read-back of all 1024 bytes through the pins.

### The debug stream (`tv_debug.v`, `ui_in[5]` high)

`uo_out[7]` becomes a serial output, 8 data bits, no parity, 115200 baud (one bit is 142
clocks). Everything the network sees and decides is on it:

| Packet | Bytes | When |
|---|---|---|
| `F0`, 16 band levels | 17 | every frame (20 ms) |
| `F1`, the number of classes, each class's running score (3 bytes, low first), the last class accepted, the LEDs | 4 + 3 per class | every decision (160 ms) |

This is the way to see how loud the microphone is in each band, to set the gain, and to
choose a threshold for new weights.

The band levels are read back from the RAM, where the front end has just written them, in
the clocks neither the engine nor the front end uses it; the scores come from the engine's
registers after each decision.

### Weight banks (`ui_in[7:6]`)

The header and weights fit in 64 KB. `ui_in[7:6]` chooses which 64 KB of the flash's first
256 KB the chip reads, so one flash can hold four word sets or four trainings and the pins
choose between them. Change them with the chip in reset.

## Memory map

The 1,024 bytes of RAM, as `tv/hw.py` lays them out for the network above:

| Bytes | Use |
|---|---|
| 0 .. 47 | layer 1's input: 3 columns of the 16 band levels |
| 48 .. 239 | layer 2's input: 3 columns of 64 |
| 240 .. 431 | layer 3's input |
| 432 .. 623 | layer 4's input |
| 624 .. 815 | layer 5's input |
| 816 .. 879 | the linear layer's input: 1 column of 64 |
| 880 .. 1023 | the front end's filter state: 16 bands of 9 bytes |

The network's 880 bytes and the filter state's 144 fill the RAM exactly.

## Flash image

Everything that makes the chip listen for a particular set of words, and everything that can
be configured, is in the QSPI flash. Nothing has to be set in the chip itself.

**Where it is.** The flash is divided into banks of 64 KB (10000h bytes), and `ui_in[7:6]`
chooses the bank: bank 0 starts at flash address 000000h, bank 1 at 010000h, bank 2 at
020000h and bank 3 at 030000h. Every address below is an offset within the chosen bank, and
the 32-byte header is at offset 0, the very first bytes of the bank. The flash must answer
the Fast Read Quad I/O command (EBh) with a 24-bit address, and its QE bit must be set.

**When it is read.** The chip reads header bytes 0 to 15 just before every decision (every
160 ms, or 80 ms), for the first time about 160 ms after reset. Until that first read every
option is off. A change in the flash therefore takes effect at the next decision, without a
reset (except the bank pins, which should be changed in reset). The per-class entries are
read when they are needed: a word's own threshold at every decision in which it is the
best word, and its LED action, label, color and program address when it is accepted.

**Making one.** `tv/hw.py` builds the image: `python -m tv.hw runs/<name>/weights.npz`
writes `test/flash.bin`, and `hw.flash_image(...)` takes every option below as an argument.

### The map of a bank

| Offset | Size | Contents |
|---|---|---|
| 0000h | 32 | the header (next table) |
| 0020h | 53,458 for 9 classes | the weights, layer after layer; 66 more bytes per extra class |
| after the weights | up to FE3Fh | the programs, if any (4 bytes per command) |
| FE40h | 64 | program table: 4 bytes per class |
| FE80h | 64 | color table: 4 bytes per class |
| FEC0h | 64 | threshold table: 4 bytes per class |
| FF00h | 256 | label table: 16 bytes per class |

A class is one output of the network: class 0 is silence, class 1 is "unknown word", and
classes 2 to 15 are the words. Every per-class table has 16 entries, and the entry of class
c is at the table's offset plus c times the entry size.

### The header (offset 0, 32 bytes)

| Byte | Bits | Name | Meaning |
|---|---|---|---|
| 0, 1, 2 | all | threshold | A 24-bit number, low byte first. A word is accepted when its score beats the better of silence and unknown by more than this. 6144 (`00 18 00`) with the weights here |
| 3 | 3..0 | classes | The number of classes minus one (8 for the nine classes of the color words; 15 at most) |
| 3 | 7..4 | mic sample clock | At which of the 16 clocks of a microphone SCK period a data bit is taken: clock number = 7 XOR this value. 0 means clock 7, the last before SCK rises (standard) |
| 4 | 7..4 | key | Must be Ah. With any other value (00h of an old image, FFh of an erased flash) bits 3..0 of this byte, the mic sample clock, and bytes 13, 14 and 15 are all taken as 0 |
| 4 | 0 | display | `uio[6]` and `uio[7]` are I2C SCL and SDA to an HT16K33 14-segment display (otherwise both are held high) |
| 4 | 1 | pixels | `uo_out[2]` is the data line of a WS2812 (NeoPixel) chain instead of LED 0 |
| 4 | 2 | debug pin | With `ui_in[5]` high the debug stream is on `uo_out[3]` instead of `uo_out[7]` |
| 4 | 3 | game echo | In the game, a color the player says right sounds its tone |
| 5 | all | red level | How bright the pixels' red is, 0 to 255 |
| 6 | all | green level | The same for green |
| 7 | all | blue level | The same for blue |
| 8 to 12 | 5..0 | pixel palette | One byte per LED, 0 to 4: the color of the pixel that shows that LED. Bits 1..0 red, 3..2 green, 5..4 blue, each 0 off, 1 a quarter, 2 half, 3 all of that color's level. Bits 7..6 unused |
| 13 | 0 | AGC on | Automatic gain; `ui_in[3:2]` is then ignored |
| 13 | 3..1 | AGC limit | The most gain it may use, as a power of two (6 is x64, the most there is) |
| 13 | 5..4 | AGC release | How long the sound must stay quiet before a step up: 0 = 2 s, 1 = 1 s, 2 = 4 s, 3 = 0.5 s |
| 13 | 6 | fast | A decision every 80 ms instead of every 160 ms |
| 13 | 7 | | unused, 0 |
| 14 | all | RAM test | 5Ah: the chip becomes a RAM tester at the first decision, until the next reset. Anything else: normal |
| 15 | 0 | seven pixels | The chain has seven pixels, not five. In the game its colors are on pixels 0, 2, 4, 6; otherwise the color words paint the pixels one after the other |
| 15 | 1 | word tones | Outside the game, `uo_out[7]` sounds a 0.2 s tone for every accepted word (a pitch per class) instead of changing level |
| 15 | 2 | class view | `uo_out[5:2]` shows the class number of the last word and `uo_out[6]` that there has been one, instead of the five LEDs |
| 15 | 5..3 | mic word start | The microphone's word starts this many SCK periods later than I2S says, as a two's complement number, -4 to 3. 0 is standard I2S |
| 15 | 6 | mic right | The microphone's word is in the right half of the WS period, not the left |
| 15 | 7 | programs | Outside the game, an accepted word can start a program (see the program table) |
| 16 to 31 | | LED actions | One byte per class, 0 to 15: what accepting that class does to the five LEDs (next table) |

An LED action byte:

| Bits | Meaning |
|---|---|
| 4..0 | a mask: which of the five LEDs (bit 0 is the LED on `uo_out[2]`) |
| 6..5 | what to do with them: 0 turn them on, 1 turn them off, 2 show exactly them (the others go off), 3 toggle them |
| 7 | unused, 0 |

So 01h turns LED 0 on, 5Fh shows all five ("on"), 40h shows none ("off", which also wipes
painted pixels), and 00h does nothing. In the game, the words whose action is "turn on LED
0, 2, 3 or 4" are the four colors, "show all" starts a game and "show none" stops it.

The header of the image in this repository (nine classes, no options):

```
00 18 00 08  A0 20 20 20  03 0C 30 0B  3F 00 00 00
00 00 01 02  04 08 10 5F  40 00 00 00  5F 40 00 00
```

Read as: threshold 001800h = 6144; 9 classes, standard microphone clock; key Ah, no
options; pixel levels 32, 32, 32; the palette red, green, blue, yellow, white; no automatic
gain; no RAM test; nothing in byte 15; then the actions: classes 0 and 1 do nothing, red to
white turn on LEDs 0 to 4, "on" shows all five and "off" none. (Bytes 28 and 29 are "start"
and "stop" of the second word set, which this network does not have.)

### The weights (offset 0020h)

One layer after the other, in the order the network runs them. Within a layer, for each
output: its bias (2 bytes, low byte first, signed), then for each kernel tap, oldest column
first, one signed byte per input channel.

| Offset | Size | Layer |
|---|---|---|
| 0020h | 3,200 | convolution 1: 16 inputs, 64 outputs, kernel 3 |
| 0CA0h | 12,416 | convolution 2: 64 inputs, 64 outputs, kernel 3 |
| 3D20h | 12,416 | convolution 3 |
| 6DA0h | 12,416 | convolution 4 |
| 9E20h | 12,416 | convolution 5 |
| CEA0h | 66 per class | the linear layer: 64 inputs, one output per class |

### The per-class tables

| Table | Entry of class c | Bytes of the entry |
|---|---|---|
| Programs | FE40h + 4c | 0, 1: the offset of the word's program in this bank, low byte first. 2: 01h if the word has a program; anything else, none. 3: unused |
| Colors | FE80h + 4c | 0, 1, 2: red, green, blue, as the painted pixel is to show them (not scaled by the header's levels). 3: 01h if the word has a color; anything else, none |
| Thresholds | FEC0h + 4c | 0, 1, 2: a threshold for this word alone, low byte first, used instead of the header's. If byte 2 is FFh the word has none. 3: unused |
| Labels | FF00h + 16c | Eight characters for the display, two bytes each, low byte first: bit 0 segment A, bit 1 B, ... bit 13 N, bit 14 the decimal point. A pattern with bit 15 set is blank. Words longer than four characters scroll |

An erased flash (FFh) in any of these tables means "none" for that class, so an image
without a table works as before the table existed.

A program is a list of 4-byte commands (END, LOOP, LEDS, SET, TONE, DELAY) anywhere
between the weights and FE40h; the commands are described under "Programs" above.

The flash is read with Fast Read Quad I/O (EBh) and must have its QE bit set. Nothing in the
logic knows which words the weights stand for, so a different word set, threshold or LED
behaviour is a different flash image. What is fixed in the silicon is the shape of the
network and the front end.

## Clocks and time budget

The clock is 16.384 MHz, chosen so that 1,024 clocks are one 16 kHz sample. It must not be
below 16.0 MHz: the microphone's SCK is clk/16, and the MSM261S4030H0 needs at least 1 MHz.

| Period | Clocks | What has to fit |
|---|---|---|
| One sample | 1,024 | the front end: 16 bands, 708 clocks at most (the testbench checks) |
| One frame (320 samples, 20 ms) | 327,680 | the engine: about 214,600 clocks in the busiest frame, when every layer runs, and about 1,000 more for a program's 16 commands (the testbench checks that it is waiting again when the next frame starts) |
| One output column (8 frames, 160 ms) | 2,621,440 | one decision |

The busiest frame reads all 53,458 weight bytes at four clocks each. Most frames read only
layer 1's 3,200.

## Training

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="tv_training_dark.png">
  <source media="(prefers-color-scheme: light)" srcset="tv_training.png">
  <img alt="Training flow" src="tv_training.png" width="900">
</picture>

**Data.** "on" and "off" come from Google Speech Commands, the five colours and "off" from the
Multilingual Spoken Words Corpus, and both supply words for the "unknown" class. About 150 of
those were chosen to sound like the keywords ("right", "wait", "clean", "hello"). No speaker
is in more than one of the train, dev and test splits.

**Windows.** A training example is three seconds of audio with one to three words one after
the other, at random positions, levels and spacings (0.7 to 1.3 seconds apart), usually over
background noise. Each goes through the integer front end, so the network trains on exactly
the bytes the chip will produce.

**Loss.** The loss is on the chip's own running score at every output column: the word's class
in the half second after each word, silence well away from any word, and nothing asked in
between. Training is first in floating point with batch normalization, which is then folded
into the convolutions, and then continues with the weights and activations rounded to their
integer steps.

**Report.** The script runs the chip's accept rule in integer arithmetic on the test windows
and chooses the threshold on the dev set (the lowest that accepts no more than 5% of unknown
words).

### Results with the weights in this repository

`runs/s64-multi`, threshold 6144.

Test windows (measured before the re-arm rule was changed):

| | Clean | Noisy |
|---|---|---|
| Keywords heard | 64% | 53% |
| Unknown words accepted | 4.3% | 4.6% |
| Silence or noise accepted | 0% | 0% |

Continuous sequences of the seven words by test-set speakers, 280 words per row
(`tools/sequence_test.py`):

| A word every | Heard | Other accepts |
|---|---|---|
| 1.0 s | 68% | 15 |
| 1.5 s | 80% | 7 |
| 2.0 s | 74% | 3 |

For comparison, the same network trained and tested on single one-second clips, taking simply
the best class, scores 92% clean. The gap is the cost of a threshold low enough in false
accepts to be usable, and of data: the colour words are cut from fluent read speech, which is
not how someone says "red" to a lamp. Recordings through the real microphone are the next
step.

Two things learned along the way:

- **The cheap front end is not the limit.** FFT-based features with the same 16 bands scored
  the same, and 40 bands at twice the frame rate gained 3 points.
- **Size helps slowly.** 14k, 53k, 304k and 1.4M weights scored 91.9%, 92.2%, 92.7% and 93.7%
  on one-second clips.

## Verification

`test/check.py` builds a case from the training data (speech samples, a flash image), runs
the RTL in Icarus Verilog with models of the microphone and the flash, and compares a trace
with `tv/hw.py`'s reference model:

| Trace line | Compared |
|---|---|
| `F` | every band level the front end writes |
| `L` | every output of every layer |
| `S` | all running scores at every decision |
| `D` | the LEDs and the last class accepted |

The RTL has matched on up to 350 frames (7 seconds of speech) with the trained network, and
with random 16-class and 5-class networks with random LED actions.

`test/ci/` holds one such case so that the `test` workflow can run without the datasets:
120 frames, 20,325 trace lines.

**On the FPGA breakout** (`fpga/`, `host/fpga_test.py`): the demo board programs the QSPI
PMOD's flash and plays test-set speech into `ui_in[0]` as an I2S microphone would. The FPGA
accepted the same words in the same order as the reference model in every run, at gain
settings x1, x16 and x64. `host/live.py` streams a computer's microphone the same way.

The three additions were checked on the FPGA as well:

| What | How | Result |
|---|---|---|
| Debug stream | `host/fpga_test.py --debug`: the board captures `uo_out[7]` (PIO and DMA) over 8 s of speech | all 10,306 bytes the reference model predicts, the same |
| Weight banks | banks 1 and 2 programmed with thresholds 1,500 and 14,000, bank 0 left at 6,144, bank 3 erased | each bank accepts exactly what the reference model accepts with that bank's threshold; the erased bank accepts nothing |
| Game | `host/game_test.py` plays it: watches the LEDs and the tone, answers with test-set words | rounds answered, a wrong color gives the buzz and the right score, "on" restarts, "off" stops; sequences differ from game to game |

`make -C test game` runs the game alone against a player in the testbench (96,302 checks),
`make -C test display` the display against a model of the HT16K33, `make -C test bist` the
RAM's self-test against a RAM with injected faults, `make -C test beep` the tone per word, and `make -C test ramtest` the RAM test
mode on the whole design, writing and reading all 1024 bytes through the pins.

**At gate level** (`make -C test gl`): the hardened netlist with the SRAM macro's own model,
against the RTL, comparing every write to the RAM and every change of the outputs.

## Physical design

A 3x4 block of gf180mcuD (1075.76 x 736.96 um). The SRAM macro (301.3 x 515.8 um) sits in
the bottom left corner, turned so that its pins face the logic above it; signal routing over
it is blocked, because only Metal4 is free there and it carries the power stripes.

| | Run h16 |
|---|---|
| Standard cells | 0.168 mm2 synthesized |
| Fill outside the macro | 35% |
| Routing | no violations |
| LVS | circuits match |
| Magic DRC | no errors |
| Setup at 61 ns, slow corner (125 C, 3.0 V) | +9.5 ns |
| Hold | +0.21 ns |
| Tiny Tapeout precheck | 13 of 13 checks pass |

The first version used two of the PDK's own 512 x 8 SRAM macros (0.42 mm2 for the 1 KB).
Those have a layer (58/0) that the precheck does not allow, and Magic reports their bit
cells as DRC errors. The Open Circuit Design macro is a 3.3 V rework of the same design at
0.155 mm2, with neither problem.

How the logic got to this size: the filter state moved from 1,104 registers into the RAM,
the filter multiplier became digit-serial, and the hold fixer was stopped from using the slow
delay cells, which had been landing in setup-critical paths.

### Chip art

Calvin is on the chip, in Metal4, in the upper left corner of the block above the SRAM, between the first and
second pairs of power stripes from the left: 60 x 73 pixels of 0.5 um, 30 x 36.5 um, the
widest that fits between two pairs of the stripes that share that layer. Under him the ten rows of cells are cut out of the floorplan (no
cells, filler or Metal1 rails), the router is kept off all four layers and dummy fill is
excluded, so he lies on bare oxide. The picture is only in the GDS, not in the netlist.
`make -C harden art` rebuilds the cell from `art/calvin.png`; the flow steps are in
`harden/librelane_plugin_tiny_voice_art.py`.

![Calvin in Metal4, from the final GDS (Metal4 bright, the layers below dim)](calvin.png)

## Limits and open items

- **Recognition rate.** About three words in four at a natural pace, from public recordings
  only.
- **Power-up.** The RAM starts with whatever it held, so the first second after reset is
  meaningless.
- **Word length.** An output column sees about 0.4 seconds and the running score spans about
  0.6, so the design suits short words, not phrases.
- **The game needs a patient player.** A color that is missed, followed by one that is heard,
  ends the game, and about one word in four is missed at a natural pace. Waiting for each
  LED flash avoids it.
- **Slew warnings** remain at the slow corner; timing passes with them.
- **The SRAM macro** has no silicon history that I know of on this shuttle's flow; its
  layout passes DRC and LVS here.

## Repository map

| Path | What |
|---|---|
| `src/` | the RTL, `net_params.vh` (written by `tv/hw.py`), the harden configuration |
| `tv/frontend.py` | the front end in integer arithmetic |
| `tv/data.py` | the datasets, splits, augmentation and feature caches |
| `tv/model.py` | the network, its integer form and the integer inference |
| `tv/hw.py` | RAM and flash layout, the flash image, the streaming reference model |
| `train.py`, `train_stream.py` | training on one-second clips, and for the chip's decision rule |
| `tools/` | corpus extraction, the sequence test, these diagrams, the social preview |
| `test/` | the testbench, `check.py`, the stored case in `ci/`, the game's own testbench |
| `host/` | the FPGA tests (`fpga_test.py`, `game_test.py`) and the live microphone stream (`live.py`) |
| `harden/` | the local LibreLane flow for the 3x4 block |
| `local_build/` | the GDS, LEF and netlist the `gds` workflow publishes |
| `docs/` | this document, `info.md` for the datasheet, the diagrams as text (`tv_*.txt`) and images |
