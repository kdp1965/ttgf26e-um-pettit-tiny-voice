## How it works

Tiny Voice is a keyword spotter. It listens to an I2S microphone and says which of a small
set of words it heard, by lighting LEDs or by putting the word's class number on its outputs.
With the weights in this repository the words are **red, green, blue, yellow, white, on** and
**off**: a colour turns its LED on, "on" lights all five, "off" turns them all off.

![Block diagram](tv_system.png)

Three stages, all in integer arithmetic:

1. **Front end.** The chip drives the microphone's clocks and takes 16 kHz samples. Sixteen
   two-pole band-pass filters (200 Hz to 6 kHz) run on every sample, and every 20 ms the
   level of each band becomes one byte on a logarithmic scale.
2. **Network.** Five layers of 1-D convolution over time with 64 channels and ReLU, then a
   linear layer giving one score per class. Weights are signed 8-bit numbers streamed from an
   external QSPI flash; each layer keeps its last three input columns in an on-chip RAM.
3. **Decision.** Each class has a running score, `s = s - s/4 + new score`. A word is accepted
   when its score beats "silence" and "unknown" by more than a threshold, once per utterance.

The 1 KB RAM is one 1024 x 8 SRAM macro (Open Circuit Design's 3.3 V library for gf180mcu). It holds the network's column
history (880 bytes) and the state of the 16 filters (144 bytes).

Nothing in the chip knows which words it listens for. The flash starts with a 32-byte header
(the threshold, the number of classes, up to 16, and what accepting each class does to the
LEDs) followed by about 53 KB of weights. A different word set is a different flash image:
`tv/`, `train_stream.py` and `tv/hw.py` in the repository are the training code, and the
README describes the flash format.

With the current weights, trained on public recordings, the reference model hears about three
words in four spoken at a natural pace by speakers it was not trained on. Recordings through
the real microphone should improve that.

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

## External hardware

- An I2S microphone that takes its clocks from the chip, such as the MSM261S4030H0:
  SCK on `uo_out[0]` (1.024 MHz), WS on `uo_out[1]` (16 kHz), SD on `ui_in[0]` with a
  100 k pull-down, L/R tied low, CHIPEN tied high.
- A QSPI flash on the bidirectional pins with the pinout of the Tiny Tapeout QSPI PMOD
  (`uio[0]` CS, `uio[1]` D0, `uio[2]` D1, `uio[3]` SCK, `uio[4]` D2, `uio[5]` D3). `uio[6]`
  and `uio[7]`, the PMOD's RAM selects, are held high.
- Five LEDs on `uo_out[6:2]`, or the demo board's 7-segment display.
