// SPDX-License-Identifier: Apache-2.0
//
// tv_beep: a short tone for every accepted word, outside the game.
//
// Without this, uo_out[7] changes level once per accepted word: a strobe
// for logic, but through an amplifier a click.  With it (a bit in the
// flash header) the pin carries a tone for 0.2 s instead, and each class
// has its own pitch, so that the words can be told apart by ear:
//
//     half period = (40 - class) * 512 clocks
//
// which is 421 Hz for class 2, the first word, rising to 640 Hz for class
// 15.  A word accepted while a tone sounds starts its own tone at once.
`default_nettype none

module tv_beep (
    input  wire       clk,
    input  wire       rst_n,         // synchronous, active low
    input  wire       en,            // tones are wanted
    input  wire       frame_tick,    // one clock every 20 ms
    input  wire       heard,         // one clock: a word has been accepted ...
    input  wire [3:0] lastk,         // ... of this class
    output reg        tone           // a square wave for a buzzer or an amplifier
);

  // How long a tone lasts, in frames of 20 ms
  localparam [3:0] T_BEEP = 4'd10;

  // ---------------------------------------------------------------------
  // Registers
  // ---------------------------------------------------------------------
  reg  [3:0]  left;                   // frames left of the tone, 0 = silent
  reg  [14:0] half;                   // the tone's half period, in clocks
  reg  [14:0] tc;                     // clocks into the half period

  // The half period for the class just accepted
  wire [5:0]  steps = 6'd40 - {2'b00, lastk};

  always @(posedge clk) begin
    if (!rst_n || !en) begin
      left <= 4'd0;
      tone <= 1'b0;
      tc   <= 15'd0;
    end else begin

      // A word starts a tone; the tone runs out by itself
      if (heard) begin
        left <= T_BEEP;
        half <= {steps, 9'd0};
      end else if (frame_tick && left != 4'd0) left <= left - 4'd1;

      // The square wave
      if (left == 4'd0) begin
        tone <= 1'b0;
        tc   <= 15'd0;
      end else if (tc >= half - 15'd1) begin
        tc   <= 15'd0;
        tone <= ~tone;
      end else tc <= tc + 15'd1;
    end
  end

endmodule

`default_nettype wire
