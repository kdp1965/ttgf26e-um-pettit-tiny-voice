## Teaching Tiny Tapeout to listen

Tiny Voice is a neural network based keyword spotter. It listens to an I2S microphone and indicates which of a small
set of words it heard, by lighting LEDs, putting the word's class number on its outputs, playing
notes and/or displaying the word on a 14-segment I2C display.
With the weights in this repository the words are **red, green, blue, yellow, white, on** and
**off**: a color turns its LED on, "on" lights all five, "off" turns them all off.

![Block diagram](tv_overview.png)

The features of Tiny Voice are:
 - An I2S front end for receiving sampled audio directly from a microphone.
 - Manual or Automatic Gain Control for input audio.
 - A neural network of five convolution layers of 64 channels and a linear layer, using 8-bit signed weights.
 - 53 KB of weights stored in QSPI flash.
 - On-die 1 KB SRAM with the following:
   1. Holds the layers' results and the filters' state.
   2. Has a self-test after reset.
   3. Supports a manual test mode.
 - Four selectable weight banks.
 - One detection threshold for all words, or one per word.
 - Multiple detection display options:
   1. Simple 5 LED output pins.
   2. 4-bit class number bus.
   3. NeoPixel chain (5 or 7 pixels).
   4. Four digit 14-Segment Alphanumeric I2C display.
   5. Audio tone generator.
   6. Debug UART stream.
 - Includes a memory game played by voice.
 - Detected words can run a program from flash.

## The neural network classifier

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

## The front end: turning sound into 16 numbers

![The front end](tv_frontend.png)

A microphone delivers a stream of samples: 16,000 numbers per second, each one the air
pressure at that instant. That stream is a poor thing to recognize words from directly. The
same word said twice never gives the same samples, and what tells "red" from "green" is not
any single sample but *which pitches are loud, and when*. The front end's job is to turn the
samples into exactly that: how loud the sound is in each of 16 pitch ranges ("bands"), 50
times a second. It is a small, crude version of what the inner ear does.

The diagram reads left to right, and every block is visited once per band for every sample.

- **I2S receiver.** The chip generates the microphone's two clocks and shifts in its answer,
  one bit at a time: a 24-bit sample 16,000 times a second. Sixteen of those bits are kept;
  which sixteen is the gain setting on `ui_in[3:2]`, so a quiet microphone can be made up to
  64 times louder without any multiplier.
- **Difference.** Each sample has the sample from two steps earlier subtracted from it
  (`x[n] - x[n-2]`). Anything that changes slowly, such as a constant offset from the
  microphone or mains hum, is nearly the same in both samples and cancels. What is left is
  the part of the sound that speech lives in.
- **Band filter.** A band filter is a little calculation that "rings" at one pitch, the way
  a wine glass rings at one note: sound near that pitch passes through, everything else
  fades. There are 16 of them, tuned from 200 Hz (a low voice) to 6 kHz (the hiss of an
  "s"), spaced closer together at the low end, where the ear and speech carry more detail.
  Each filter needs only its own last two outputs and three fixed numbers (its
  coefficients): `new = b0 * input + a1 * last + a2 * one before last`. "Two poles" means
  those two remembered outputs; "Q14" means the coefficients are whole numbers that stand
  for fractions in units of 1/16384, so no floating point is needed.
- **Level sum.** A filter's output swings positive and negative at its pitch. The loudness
  is how far it swings, so the size of each output (its sign thrown away) is added to a
  running sum for that band.
- **Log level.** After 320 samples (20 ms: one "frame") each band's sum is turned into one
  byte, 0 to 255, on a logarithmic scale: every 8 steps is a doubling of loudness. Hearing
  works the same way, and it has a practical benefit: saying a word twice as loud adds the
  same small number to every band instead of doubling everything, so the pattern the network
  sees barely changes. The sums are then cleared for the next frame.

The red boxes are the memory. There are no registers for the filters at all: each band's two
remembered outputs and its sum (three bytes each, nine bytes per band, 144 bytes in all)
live in the shared 1 KB RAM, and are read, updated and written back as the bands take their
turn. The 16 level bytes of a frame go into the same RAM, where the network picks them up.

There is also only **one multiplier** for all 16 filters, and it is a slow, small one: it
takes the coefficient 4 bits at a time, one piece per clock, adding as it goes. That is
affordable because there is plenty of time: the chip's clock gives 1024 clocks per sample,
and the busiest sample uses 708 of them.

The result of all this: every 20 ms, a column of 16 bytes that says "this much energy at
each pitch, right now". Laid side by side those columns are a picture of the sound, with
time running left to right and pitch bottom to top. A spoken word is a shape in that
picture, and recognizing shapes is what the network is for.

## The network: from 16 numbers to a word

![The network](tv_network.png)

A neural network sounds mysterious, but each piece of it is simple arithmetic. The basic
unit, called a **channel** here, does this:

1. take a set of input numbers,
2. multiply each one by its own fixed number (a **weight**), and add all the products up,
3. add one more fixed number (the **bias**),
4. if the total is negative, make it zero; then scale it down to fit in a byte (0 to 255).

That is all. A channel is a *detector*: its output is large when the inputs match the
pattern its weights describe, and zero otherwise. A positive weight means "I want this
input to be large", a negative weight means "I want it small", and a weight near zero means
"I don't care". Step 4 (throwing away negative totals) is what makes it a detector rather
than plain averaging: a channel either sees its pattern or stays silent.

Nobody chooses the weights by hand. They are found by training (next section), and they are
the only thing that makes this a detector of "red" and not of something else. That is why
they are in the flash and not in the chip.

**Layers.** A layer is 64 such channels looking at the same inputs, each with its own
weights, so each learns to detect something different. The layers are stacked, each one
looking at the outputs of the one before:

- **Layer 1** looks at the front end's 16 band levels. Each of its 64 channels sees the
  **last three frames** at once (3 x 16 = 48 numbers), so it can detect not only "this pitch
  is loud" but "this pitch is *getting* louder" or "the energy is moving upward". These are
  small fragments of sound: the start of a hiss, a rising tone.
- **Layers 2 to 5** each look at the last three columns of the 64 outputs of the layer below
  (3 x 64 = 192 numbers per channel). They detect combinations of fragments, then
  combinations of those. By layer 5 a channel can mean something like "an 'r' sound followed
  by an open vowel".
- **Linear layer.** The last block has one channel per class (silence, unknown, and the
  words) and no "negative becomes zero" step. Its outputs are **scores**: how strongly the
  last stretch of sound looks like each class.

**Stride, and the numbers under the boxes.** Speech changes quickly at the scale of
fragments and slowly at the scale of words, so the upper layers do not need to run as often.
A layer marked "stride 2" produces one output column for every two input columns. The
figures under the boxes are how many columns per second each block produces: 50 from the
front end into layer 1, 25 after layer 2, 12.5 after layer 4, and 6.25 after layer 5. So
the scores are updated 6.25 times a second, once every 160 ms. Each halving also doubles the
stretch of time one column covers: a single column out of layer 5 has been influenced by
about 0.4 seconds of sound, roughly the length of a short word.

**What it costs in hardware.** The whole network is one multiplier and one adder, used over
and over. For each output the chip reads the bias and then the weights one after another
from the flash, a byte every four clocks; for each weight it reads the matching input byte
from the RAM, multiplies, and adds to the total. In the busiest frame, when every layer
runs, that is about 53,000 multiply-and-add steps, which takes 13 ms of the 20 ms available.

The network never needs more than the last three columns of any layer's input, so that is
all it keeps: 3 x 16 bytes for layer 1 and 3 x 64 for each of layers 2 to 5, plus 64 for the
linear layer: 880 bytes. Together with the front end's 144 that fills the 1 KB RAM exactly.
The weights are much bigger (about 53 KB), which is why they live outside the chip.

**From scores to a word** (the green box). One set of scores is not trusted on its own; a
single odd-sounding moment could fool it. Each class keeps a **running score** that is
mostly its old value plus the new one: `s = s - s/4 + new`. This is a short memory, about
the last four updates (0.6 seconds), so a word has to look like "red" for most of its length
to build up a high score.

A word is accepted when the best word's running score beats both "silence" and "unknown" by
more than a **threshold** (a number in the flash). "Unknown" is a class in its own right:
the network was shown thousands of other words and noises and taught to answer "unknown"
for them, which is what keeps it from calling every sound one of its seven words. Finally, a
word is accepted only once: the same word is not accepted again until the scores have
fallen back, so one long "reeeed" is one word, not three.

## Training: where the weights come from

![Training](tv_training.png)

The chip does the arithmetic; **training** is how the 53,000 weights get their values. It
happens on a computer, once, before anything is put in the flash. The idea is trial and
correction: show the network a recording whose word is known, see what scores it gives,
and nudge every weight a tiny amount in the direction that would have made the right
score higher and the wrong ones lower. Repeat this millions of times over hundreds of
thousands of recordings and the weights settle into detectors that work. The diagram
follows the data through that process.

- **Recordings** (yellow). Two public collections of single spoken words, recorded by many
  thousands of volunteers on their own computers and phones: Google's *Speech Commands* and
  the *Multilingual Spoken Words Corpus*. They provide the seven words, and a large number
  of *other* words, which become the "unknown" class. Different people are used for training
  and for testing, so the test asks "does it work for a voice it has never heard?".
- **3 second windows.** The chip does not get neat one-word clips; it listens all the time,
  and a word can start at any moment, right after another one. So the training examples are
  built to look like that: three-second stretches with one to three words placed at random
  times, usually over background noise, at random loudness. The network is also graded the
  way the chip decides: on its running score, which should point to the word in the half
  second after each word and to "silence" well away from any word. Training this way,
  together with a change to the accept rule, took the share of words heard when spoken one
  second apart from about a third to about two thirds.
- **Integer front end.** Each window goes through `tv/frontend.py`, which does the same
  filtering as the chip's front end, with the same whole-number arithmetic, bit for bit. The
  network is therefore trained on exactly the numbers the chip will produce, not on an
  idealized version of them.
- **Training.** The nudging described above needs fractions (a weight may have to move by a
  thousandth), so the network is trained with ordinary floating-point numbers, with a
  standard helper called batch normalization that keeps the numbers in each layer in a
  sensible range while they are still changing. At the end the helper is folded into the
  weights ("fold" in the diagram). Then the weights are rounded to whole numbers from -128 to
  127, one byte each, and training continues for a while with the rounded values, so that
  the network adjusts to the small errors rounding causes.
- **Weights and threshold** (tan). The result is a file of weights and the threshold. The
  threshold is chosen by running the finished network, in whole-number arithmetic and with
  the chip's accept rule, over recordings kept aside for the purpose: the lowest value at
  which no more than one in twenty "unknown" words is mistaken for a keyword.
- **`hw.py`: flash image and reference model.** This script does two things. It packs the
  weights, the threshold, what each word does to the LEDs and the words' spellings into the
  flash image. And it contains a **reference model**: a plain Python program that performs
  the chip's calculation step by step, in the same order, with the same whole numbers.
- **RTL in simulation** (green). The chip's logic is simulated on the same recordings, with
  models of the microphone and the flash attached, and every number it produces (each band
  level, each output of each layer, each score, each decision) is compared with the
  reference model. They have to be *equal*, not close. That is what gives confidence that
  the silicon will hear exactly what the training measured.

Because the chip knows nothing about the words, teaching it new ones is this pipeline run
again with different recordings: no new chip, only a new flash image. With the weights in
this repository the result is about two words in three heard when they come one second
apart, and about four in five at one and a half seconds, from speakers the network was not
trained on.

## How to test

Set the clock to 16.384 MHz (not below 16.0 MHz: the microphone's clock is clk/16 and must
stay at or above 1 MHz). Program the flash with `test/flash.bin` (written by
`python -m tv.hw runs/<name>/weights.npz`; the QE bit of the flash must be set). Reset, and
say one of the words about 20 cm from the microphone.

`uo_out[6:2]` shows the five LEDs. A flash image can ask for the class number of the last
word accepted instead (header byte 15, bit 2: the number on `[5:2]`, and `[6]` high once
there has been a word).

`ui_in[1]` is the enable for `uo_out[7]`: the pin stays low unless `ui_in[1]` is high. A
speaker or amplifier on that pin can so be kept quiet, for instance while the flash is
programmed or another design is selected and the pin would otherwise click.

`ui_in[3:2]` is the microphone gain: 0 x1, 1 x4, 2 x16, 3 x64 (or the flash can turn on the
automatic gain, below). With a real MEMS microphone
at arm's length start at x16.

`uo_out[7]` changes level every time a word is accepted. Classes 0 and 1 are silence and
unknown; with these weights 2 to 8 are red, green, blue, yellow, white, on, off.

After reset the first second of output is meaningless: the RAM starts with whatever it held.

### The memory game (`ui_in[4]` high)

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

### A board of its own: display and pixels (flash header byte 4)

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

### The RAM on the pins (flash header byte 14 = 5Ah)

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
