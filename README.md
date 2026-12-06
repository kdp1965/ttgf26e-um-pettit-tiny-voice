![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg)

# Tiny Voice

A neural network based keyword spotter for Tiny Tapeout (gf180mcu, a 3x4 block). It listens
to an I2S microphone and indicates which of a small set of words it heard, by lighting LEDs,
putting the word's class number on its outputs, playing notes and/or displaying the word on
a 14-segment I2C display. With the weights here it listens for **red, green, blue, yellow,
white, on, off**; the word set, the threshold and what each word does all live in an
external flash with the weights.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/tv_overview_dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/tv_overview.png">
  <img alt="Overview block diagram" src="docs/tv_overview.png" width="820">
</picture>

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
 - Up to 14 words per bank.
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

The classifier itself, from the microphone to the accepted word:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/tv_system_dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/tv_system.png">
  <img alt="System block diagram" src="docs/tv_system.png" width="820">
</picture>

- [Datasheet page](docs/info.md): what it does, how to test it, what to connect
- [Design notes](docs/design.md): the front end, the network engine, the memory map, the flash
  image, training, verification and the physical design, with block diagrams

The repository holds both halves: the Python side (the data, the audio front end, the
network and its training, in `tv/`, `train.py` and `train_stream.py`) and the chip (`src/`,
`test/`, `harden/`). Everything the chip computes is integer arithmetic in the Python model
too, and the RTL is checked against it bit for bit.

`local_build/` holds the GDS, LEF and netlist of the local harden, which the `gds` workflow
publishes and prechecks.

## The pipeline

1. **Front end** (`tv/frontend.py`): 16 kHz signed 16-bit samples go through 16 two-pole
   band-pass filters (centres 200 Hz to 6 kHz, mel-spaced). Every 20 ms the summed magnitude
   of each band is turned into a logarithmic level, 0 to 255 in 1/8 octave steps. Result:
   16 bytes, 50 times a second.
2. **Network** (`tv/model.py`): 1-D convolutions over time with ReLU, then a linear layer that
   gives 9 scores per output column (silence, unknown, and the 7 words). Weights are signed
   8-bit, activations unsigned 8-bit, biases signed 16-bit, and the only scaling is a shift
   right by 6.
3. **Decision**: the scores are summed over the columns of the last second and the largest
   wins.

`frontend.features_ref` and `model.infer_int` are the plain integer forms to write the RTL
from. Training reports accuracy from `infer_int`, and checks that it gives exactly the same
scores as the trained graph.

## Data

| Source | Used for |
|---|---|
| Google Speech Commands v0.02 | "on", "off", 33 other words for the unknown class, background noise |
| Multilingual Spoken Words Corpus, English | the five colours, "off", about 130 other words for the unknown class (many chosen to sound like the keywords: "right", "wait", "clean", "hello", "one", ...) |

"on" is in Speech Commands only (the other corpus has no words under three letters) and the
colours are in the spoken words corpus only. Both corpora supply unknown words, so the network
cannot tell the classes apart by the recording style alone, but it has never heard "on" and
"red" from the same microphone. Recordings through the real microphone are the missing piece.

No speaker is in more than one of the train, dev and test splits. Each training clip is used
8 times with a different time shift, level, background noise and noise floor; "noisy" test
sets get the same treatment, "clean" ones only a level and a small shift.

## Running it

```
python3 -m venv ~/venvs/tinyvoice && ~/venvs/tinyvoice/bin/pip install torch numpy scipy soundfile

# data (about 40 GB is downloaded, 5 GB is kept)
mkdir -p data/speech_commands data/mswc_splits
curl -sL http://download.tensorflow.org/data/speech_commands_v0.02.tar.gz | tar -xzf - -C data/speech_commands
curl -sL https://storage.googleapis.com/public-datasets-mswc/splits/en.tar.gz | tar -xzf - -C data/mswc_splits
curl -sL https://storage.googleapis.com/public-datasets-mswc/audio/en.tar.gz | python tools/mswc_extract.py data/mswc

python -m tv.frontend          # the front end's self-check
python -m tv.data index
python -m tv.data audio
python -m tv.data features
python train.py --arch s64     # one-second clips -> runs/s64/weights.npz, report.json

python -m tv.data stream       # three-second windows of one to three words
python train_stream.py --out runs/s64-multi    # trained for the chip's decision rule
python tools/sequence_test.py runs/s64-multi/weights.npz --gap=1.5
python -m tv.hw runs/s64-multi/weights.npz     # -> src/net_params.vh, test/flash.bin
```

## The chip

`src/` is the RTL, `tv/hw.py` its reference model, and `test/check.py` runs one against the
other: every band level, layer output, score, LED state and accepted class has to be equal.

| Pin | Use |
|---|---|
| `ui_in[0]` | microphone data (I2S SD) |
| `ui_in[1]` | enable for `uo_out[7]`: the pin is low unless this is high |
| `ui_in[3:2]` | microphone gain: 0 x1, 1 x4, 2 x16, 3 x64 |
| `ui_in[4]` | game mode: a memory game played by voice (say "on", then say the colors back) |
| `ui_in[5]` | debug stream: band levels and scores on `uo_out[7]`, 115200 baud |
| `ui_in[7:6]` | weight bank: which 64 KB of the flash holds the header and weights |
| `uo_out[0]`, `uo_out[1]` | microphone SCK (clk/16) and WS (clk/1024) |
| `uo_out[6:2]` | five LEDs; or the class number on `[5:2]` and "there has been one" on `[6]` |
| `uo_out[7]` | changes level every time a word is accepted; the game's tone; the debug stream |
| `uio` | QSPI flash on the Tiny Tapeout QSPI PMOD pinout |

The clock is 16.384 MHz. The microphone is an I2S device such as the MSM261S4030H0.

Nothing in the chip knows which words it listens for. The flash holds a 32-byte header and
then the weights (`python -m tv.hw runs/<name>/weights.npz` writes `test/flash.bin`):

| Bytes | Meaning |
|---|---|
| 0..2 | the threshold, low byte first: a word is accepted when its score beats silence (class 0) and unknown (class 1) by more than this |
| 3 | low half: the number of classes minus one; classes 2 and up are words, 16 classes at most; high half: the clock of the SCK period at which a microphone bit is taken, as 7 XOR this |
| 4 | configuration: `A0h` plus bit 0 an I2C display on `uio[7:6]`, bit 1 WS2812 pixels on `uo_out[2]`, bit 2 the debug stream on `uo_out[3]`, bit 3 the game's tone for a color said right; any value without `Ah` in its high half means none of them |
| 5..7 | how bright the pixels' red, green and blue are (0 to 255 each) |
| 8..12 | the color of each of the five pixels: bits 1..0 red, 3..2 green, 5..4 blue, each 0 off, 1 a quarter, 2 half, 3 all of that color's level |
| 13 | the automatic gain: bit 0 on (the gain pins are then ignored), bits 3..1 the most gain it may use as a power of two (6 is x64), bits 5..4 how long the quiet must last before a step up (0: 2 s, 1: 1 s, 2: 4 s, 3: 0.5 s); bit 6: a decision every 80 ms; needs `Ah` in byte 4's high half |
| 14 | 5Ah: the chip is a RAM tester from 160 ms after reset until the next reset (`src/tv_ramtest.v`) |
| 15 | bit 0: seven pixels, not five (the game's colors on pixels 0, 2, 4, 6; otherwise the words paint the pixels one after the other); bit 1: outside the game, a 0.2 s tone on `uo_out[7]` for every accepted word, a pitch per class; bit 2: `uo_out[6:2]` shows the class number of the last word, not the LEDs; bits 5..3: the microphone's word starts this many SCK periods after the second (-4 .. 3); bit 6: the microphone's word is in the right half of the WS period; bit 7: outside the game, words can start programs (lists of commands in the flash that set pixels and LEDs, sound tones and wait: see `docs/design.md`) |
| FE40h..FE7Fh | per class 4 bytes: the address of the word's program, low byte first, and 01h if it has one |
| FE80h..FEBFh | per class 4 bytes: the word's color for the pixels, red, green, blue as they are to be sent, and 01h if it has one |
| FEC0h..FEFFh | per class 4 bytes: a threshold of that word's own, 3 bytes low first; with FFh as the third byte the word has none and the header's threshold is used |
| FF00h..FFFFh | per class 16 bytes: the word as eight 14-segment characters for the display, two bytes each, low first (bit 15 set: blank) |
| 16..31 | per class, what accepting it does to the LEDs: bits 4..0 a mask, bits 6..5 what to do with it (0 turn those on, 1 turn those off, 2 show exactly those, 3 toggle those) |

What is fixed in the chip is the shape of the network (16 bands in, five layers of 64
channels) and the front end. A word is accepted once per utterance: again only after the
scores have fallen back, or when a different word takes over.

`harden/` is the local LibreLane harden for a 3x4 gf180mcu block with one 1024 x 8 SRAM
macro from `macros/` (`make harden TAG=h1`). The RAM holds the network's column history
(880 bytes) and the front end's filter state (144 bytes).
