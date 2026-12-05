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
| RAM | 1,024 bytes in two foundry 512 x 8 SRAM macros | `src/tv_ram.v` |
| Flash reader | Turns a QSPI flash into a stream of bytes from a given address | `src/tv_flash.v` |

Everything is integer arithmetic. The same arithmetic is written in Python (`tv/frontend.py`,
`tv/hw.py`), and the RTL is checked against it value for value.

### Pins

| Pin | Direction | Use |
|---|---|---|
| `ui_in[0]` | in | microphone data (I2S SD) |
| `ui_in[1]` | in | what `uo_out[6:2]` shows: 0 the LEDs, 1 the class of the last word |
| `uo_out[0]` | out | microphone SCK, clk/16 = 1.024 MHz |
| `uo_out[1]` | out | microphone WS, clk/1024 = 16 kHz |
| `uo_out[6:2]` | out | five LEDs; or the class number on `[5:2]` and "there has been one" on `[6]` |
| `uo_out[7]` | out | changes level every time a word is accepted |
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
the second SCK period after WS falls; the chip keeps the top 16 bits.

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

- a word is **accepted** when `margin > threshold`, if the detector is armed or the best word
  is a different one from the last word accepted;
- accepting disarms the detector;
- the detector is **re-armed** when `margin <= 0`.

So a word is reported once per utterance, and a different word can follow immediately. The
second condition matters: without it, words a second apart were mostly lost, because the
score had not fallen back in between.

Accepting a word does three things: `uo_out[7]` changes level, the class number is latched
(visible on `uo_out[5:2]` with `ui_in[1]` high), and the LEDs change as the flash header says
for that class.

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

`python -m tv.hw runs/<name>/weights.npz` writes `test/flash.bin`.

| Bytes | Meaning |
|---|---|
| 0 .. 2 | the threshold, low byte first |
| 3 | the number of classes minus one (16 classes at most) |
| 4 .. 15 | zero |
| 16 .. 31 | per class, what accepting it does to the LEDs: bits 4..0 a mask, bits 6..5 the operation (0 turn those on, 1 turn those off, 2 show exactly those, 3 toggle those) |
| 32 .. 3231 | layer 1 |
| 3232 .. 15647 | layer 2 |
| 15648 .. 28063 | layer 3 |
| 28064 .. 40479 | layer 4 |
| 40480 .. 52895 | layer 5 |
| 52896 .. 53489 | the linear layer (for 9 classes) |

Within a layer, for each output: the bias (2 bytes, low first), then for each kernel tap,
oldest column first, the weight of every input channel.

The chip reads bytes 0 to 3 every time the linear layer is about to run, and one of bytes 16
to 31 when a word is accepted. Nothing in the logic knows which words the weights stand for,
so a different word set, threshold or LED behaviour is a different flash image. What is fixed
in the silicon is the shape of the network and the front end.

The flash is read with Fast Read Quad I/O (EBh) and must have its QE bit set.

## Clocks and time budget

The clock is 16.384 MHz, chosen so that 1,024 clocks are one 16 kHz sample.

| Period | Clocks | What has to fit |
|---|---|---|
| One sample | 1,024 | the front end: 16 bands, roughly 700 clocks at most |
| One frame (320 samples, 20 ms) | 327,680 | the engine: about 214,000 clocks in the busiest frame, when every layer runs |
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

Not done yet: a gate-level simulation, and simulation with the foundry's SRAM model instead
of a behavioural one.

## Physical design

A 3x4 block of gf180mcuD (1075.76 x 736.96 um). The two SRAM macros sit side by side in the
bottom left corner, turned so that their pins face the logic above them; signal routing over
them is blocked, because only Metal4 is free there and it carries the power stripes.

| | Run h14 |
|---|---|
| Standard cells | 0.169 mm2 synthesized, about 1,030 flip-flops |
| Fill outside the macros | 58% |
| Routing | no violations |
| LVS | circuits match |
| Setup at 61 ns, slow corner (125 C, 3.0 V) | +10.7 ns |
| Hold | +0.21 ns |
| Magic DRC | 4,906 errors, all inside the SRAM macros (the foundry bit cells) |
| Tiny Tapeout precheck | 12 of 13 checks pass |

The one failing precheck is the layer check: layer 58/0, which is inside three cells of the
foundry SRAM, is not on the precheck's list of allowed gf180mcu layers. The KLayout DRC and
antenna checks pass with the macros in place.

`local_build/` holds KLayout's GDS of the run. Magic's GDS of the same layout has the SRAM
macro's inner cells as extra top cells, which the precheck rejects.

How it got to this size: the filter state moved from 1,104 registers into the RAM, the
filter multiplier became digit-serial, and the hold fixer was stopped from using the slow
delay cells, which had been landing in setup-critical paths.

## Limits and open items

- **Recognition rate.** About three words in four at a natural pace, from public recordings
  only.
- **The SRAM layer in the precheck**, above.
- **Power-up.** The RAM starts with whatever it held, so the first second after reset is
  meaningless.
- **Word length.** An output column sees about 0.4 seconds and the running score spans about
  0.6, so the design suits short words, not phrases.
- **Slew warnings** remain at the slow corner; timing passes with them.
- **No FPGA build** has been made, though `TV_BEHAVIORAL_RAM` replaces the macros with an
  ordinary memory.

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
| `test/` | the testbench, `check.py`, and the stored case in `ci/` |
| `harden/` | the local LibreLane flow for the 3x4 block |
| `local_build/` | the GDS, LEF and netlist the `gds` workflow publishes |
| `docs/` | this document, `info.md` for the datasheet, the diagrams as text (`tv_*.txt`) and images |
