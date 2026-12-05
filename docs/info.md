## Teaching Tiny Tapeout to listen

Tiny Voice is a keyword spotter. It listens to an I2S microphone and indicates which of a small
set of words it heard, either by lighting LEDs or by putting the word's class number on its outputs.
With the weights in this repository the words are **red, green, blue, yellow, white, on** and
**off**: a color turns its LED on, "on" lights all five, "off" turns them all off.

![Block diagram](tv_system.png)

The classifier is three stages, all in integer arithmetic:

1. **Front end.** The chip drives the microphone's clocks and takes 16 kHz samples. Sixteen
   two-pole band-pass filters (200 Hz to 6 kHz) run on every sample, and every 20 ms the
   level of each band becomes one byte on a logarithmic scale.
2. **Network.** Five layers of 1-D convolution over time with 64 channels and ReLU, then a
   linear layer giving one score per class. Weights are signed 8-bit numbers streamed from an
   external QSPI flash; each layer keeps its last three input columns in an on-chip RAM.
3. **Decision.** Each class has a running score, `s = s - s/4 + new score`. A word is accepted
   when its score beats "silence" and "unknown" by more than a threshold, once per utterance.

The design uses a 1 KB RAM (a single 1024 x 8 SRAM macro ... Open Circuit Design's 3.3 V library for gf180mcu).
It holds the network's column history (880 bytes) and the state of the 16 filters (144 bytes).

Nothing in the chip knows which words it listens for ... that is all baked into the weights in the flash.
The flash starts with a 32-byte header (the threshold, the number of classes, up to 16, and what accepting each
class does to the LEDs) followed by about 53 KB of weights. A different word set is a different flash image:
`tv/`, `train_stream.py` and `tv/hw.py` in the repository are the training code, and the
README describes the flash format.

With the current weights, trained on public recordings, the reference model hears about three
words in four spoken at a natural pace by speakers it was not trained on.  Recordings through
the real microphone should improve that.  The plan is to create a custom PMOD containing the 
MSM261S4030H0 I2S microphone, flash (the same one on the normal QSPI PMOD) and 5 LEDs, one of each color.

The input to Tiny Voice can also be achieved by streaming to the design from your laptop microphone
through the RP2350 (this has been tested on FPGA and a Macbook Pro).

## How to test

Set the clock to 16.384 MHz (not below 16.0 MHz: the microphone's clock is clk/16 and must
stay at or above 1 MHz). Program the flash with `test/flash.bin` (written by
`python -m tv.hw runs/<name>/weights.npz`; the QE bit of the flash must be set). Hold
`ui_in[1]` low, reset, and say one of the words about 20 cm from the microphone.

| `ui_in[1]` | `uo_out[6:2]` shows |
|---|---|
| 0 | the five LEDs |
| 1 | the class number of the last word accepted on `[5:2]`, and `[6]` high once there has been one |

`ui_in[3:2]` is the microphone gain: 0 x1, 1 x4, 2 x16, 3 x64. With a real MEMS microphone
at arm's length start at x16.

`uo_out[7]` changes level every time a word is accepted. Classes 0 and 1 are silence and
unknown; with these weights 2 to 8 are red, green, blue, yellow, white, on, off.

After reset the first second of output is meaningless: the RAM starts with whatever it held.

### The memory game (`ui_in[4]` high)

The chip shows a sequence of colors, one LED and one tone at a time, and the player says the
sequence back. Each round the sequence is one color longer, up to 31.

- Idle, a light runs round the four game colors: red (`uo_out[2]`), blue (`[4]`), yellow
  (`[5]`), white (`[6]`). Green is not in the game.
- Say "on" to start. `uo_out[7]` is the tone, a square wave for a piezo buzzer or a small
  amplifier (red 310 Hz, blue 209 Hz, yellow 252 Hz, white 415 Hz).
- The same color can come twice in a row.
- After the sequence there is 0.6 s of silence; then say the colors. The LED of each color
  that was heard flashes. **Wait for the flash before saying the next color**: a word the
  chip did not hear costs nothing and can be said again, but if it misses one and hears the
  next, that next one is the wrong color.
- A wrong color ends the game: a 110 Hz buzz with all five LEDs blinking, then the number of
  rounds completed on the LEDs in binary for three seconds. "On" starts a new game; "off"
  stops one at any time.

The game reads the LED actions in the flash header, not the words, so other word sets play
it too: a class that turns on exactly one of LEDs 0, 2, 3, 4 is a color, one that shows all
five is "start", one that shows none is "stop".

### A board of its own: display and pixels (flash header byte 4)

With the standard QSPI PMOD the pins are as in the tables above. Three bits in the flash
header move things for a board made for this design. They are off unless the byte has `Ah`
in its high half, so an erased flash or an older image changes nothing.

| Bit | What changes |
|---|---|
| 0 | `uio[6]` and `uio[7]` become I2C SCL and SDA (open drain, 100 kHz) to an HT16K33 with four 14-segment characters at address 70h, such as Adafruit's alphanumeric backpack |
| 1 | `uo_out[2]` becomes the data line of five WS2812 pixels |
| 2 | the debug stream moves to `uo_out[3]`, so `uo_out[7]` keeps the strobe or the game's tone |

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

### The debug stream (`ui_in[5]` high)

`uo_out[7]` becomes a serial output, 8 data bits, no parity, 115200 baud (one bit is 142
clocks). Everything the network sees and decides is on it:

| Packet | Bytes | When |
|---|---|---|
| `F0`, 16 band levels | 17 | every frame (20 ms) |
| `F1`, the number of classes, each class's running score (3 bytes, low first), the last class accepted, the LEDs | 4 + 3 per class | every decision (160 ms) |

This is the way to see how loud the microphone is in each band, to set the gain, and to
choose a threshold for new weights.

### Weight banks (`ui_in[7:6]`)

The header and weights fit in 64 KB. `ui_in[7:6]` chooses which 64 KB of the flash's first
256 KB the chip reads, so one flash can hold four word sets or four trainings and the pins
choose between them. Change them with the chip in reset.

## External hardware

- An I2S microphone that takes its clocks from the chip, such as the MSM261S4030H0:
  SCK on `uo_out[0]` (1.024 MHz), WS on `uo_out[1]` (16 kHz), SD on `ui_in[0]` with a
  100 k pull-down, L/R tied low, CHIPEN tied high.
- A QSPI flash on the bidirectional pins with the pinout of the Tiny Tapeout QSPI PMOD
  (`uio[0]` CS, `uio[1]` D0, `uio[2]` D1, `uio[3]` SCK, `uio[4]` D2, `uio[5]` D3). `uio[6]`
  and `uio[7]`, the PMOD's RAM selects, are held high.
- Five LEDs on `uo_out[6:2]`, or the demo board's 7-segment display.
