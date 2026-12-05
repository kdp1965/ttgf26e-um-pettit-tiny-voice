// SPDX-License-Identifier: Apache-2.0
//
// tv_display: four 14-segment characters on an HT16K33 (the Adafruit
// "alphanumeric backpack"), over I2C.
//
// What it shows:
//
//   - the word last accepted.  The engine passes on the word's label from
//     the flash: eight characters, two bytes each, low byte first, already
//     as segment patterns (bit 0 segment A ... bit 13 segment N, bit 14 the
//     decimal point; a character with bit 15 set counts as blank, so an
//     erased flash shows nothing).  The font is therefore in the flash, not
//     here.  A label longer than four characters scrolls.
//
//   - in game mode, two numbers: the best score since reset on the left
//     (with a decimal point after it) and this game's score on the right.
//     The digits' patterns are the only font in the chip.
//
// The I2C side is a master that only writes, at clk/164 (100 kHz), to the
// HT16K33's address 70h, and never looks at the acknowledge bit.  Every
// frame (20 ms) it sends one transaction, in a cycle of four:
//
//     E0 21        oscillator on
//     E0 81        display on, no blinking
//     E0 EF        full brightness
//     E0 00 d0L d0H d1L d1H d2L d2H d3L d3H      the four characters
//
// so a display plugged in at any time shows the right thing within 80 ms.
//
// `scl` and `sda` are the levels of open-drain lines: 1 means released.
`default_nettype none

module tv_display (
    input  wire       clk,
    input  wire       rst_n,         // synchronous, active low
    input  wire       en,            // the display is in use
    input  wire       frame_tick,    // one clock every 20 ms
    input  wire       game_mode,     // show the scores, not the word

    // The accepted word's label, from the engine
    input  wire       lbl_start,     // one clock: a label follows
    input  wire       lbl_valid,     // one clock: lbl_data is its next byte (16 in all)
    input  wire [7:0] lbl_data,

    // The game's scores
    input  wire [4:0] score,
    input  wire [4:0] best,

    output reg        scl,
    output reg        sda
);

  // ---------------------------------------------------------------------
  // Times, in frames of 20 ms
  // ---------------------------------------------------------------------
  localparam [5:0] T_HOLD = 6'd40;    // a scrolling word rests at its start and its end
  localparam [5:0] T_STEP = 6'd15;    // and moves one character at a time

  // A quarter of an SCL period, in clocks: 4 * 41 = 164 clocks, 99.9 kHz
  localparam [5:0] QUARTER = 6'd40;

  // ---------------------------------------------------------------------
  // The label
  // ---------------------------------------------------------------------
  reg  [14:0] ch [0:7];               // eight characters as segment patterns
  reg  [7:0]  lo;                     // a character's low byte, until the high one arrives
  reg  [3:0]  li;                     // which label byte is next
  reg  [3:0]  len;                    // characters up to the last one that is not blank
  reg  [2:0]  pos;                    // the first character shown
  reg  [5:0]  tmr;                    // frames until the next move

  // The character whose high byte is arriving
  wire [14:0] ch_new = lbl_data[7] ? 15'd0 : {lbl_data[6:0], lo};

  // The last position of a word that scrolls
  wire [3:0]  pos_end = len - 4'd4;

  integer i;

  always @(posedge clk) begin
    if (!rst_n) begin
      for (i = 0; i < 8; i = i + 1) ch[i] <= 15'd0;
      li  <= 4'd0;
      len <= 4'd0;
      pos <= 3'd0;
      tmr <= 6'd0;
    end else if (lbl_start) begin
      li  <= 4'd0;
      len <= 4'd0;
    end else if (lbl_valid) begin
      // Low byte, then high byte: the character is complete.  The word
      // starts again from its first four characters.
      li <= li + 4'd1;
      if (!li[0]) lo <= lbl_data;
      else begin
        ch[li[3:1]] <= ch_new;
        if (ch_new != 15'd0) len <= {1'b0, li[3:1]} + 4'd1;
        pos <= 3'd0;
        tmr <= T_HOLD;
      end
    end else if (frame_tick && len > 4'd4) begin
      // Scrolling: rest, step to the end, rest, back to the start
      if (tmr != 6'd0) tmr <= tmr - 6'd1;
      else if ({1'b0, pos} == pos_end) begin
        pos <= 3'd0;
        tmr <= T_HOLD;
      end else begin
        pos <= pos + 3'd1;
        tmr <= ({1'b0, pos} + 4'd1 == pos_end) ? T_HOLD : T_STEP;
      end
    end
  end

  // ---------------------------------------------------------------------
  // The scores as digits
  // ---------------------------------------------------------------------

  // 0..31 as tens and ones
  function [3:0] tens(input [4:0] v);
    tens = (v >= 5'd30) ? 4'd3 : (v >= 5'd20) ? 4'd2 : (v >= 5'd10) ? 4'd1 : 4'd0;
  endfunction

  function [3:0] ones(input [4:0] v);
    ones = (v >= 5'd30) ? v - 5'd30 : (v >= 5'd20) ? v - 5'd20 : (v >= 5'd10) ? v - 5'd10 : v[3:0];
  endfunction

  // A digit as segments: A to F as on a 7-segment display, and both halves
  // of the middle bar (G1, G2)
  function [14:0] digit(input [3:0] d);
    case (d)
      4'd0:    digit = 15'h003F;
      4'd1:    digit = 15'h0006;
      4'd2:    digit = 15'h00DB;
      4'd3:    digit = 15'h00CF;
      4'd4:    digit = 15'h00E6;
      4'd5:    digit = 15'h00ED;
      4'd6:    digit = 15'h00FD;
      4'd7:    digit = 15'h0007;
      4'd8:    digit = 15'h00FF;
      default: digit = 15'h00EF;
    endcase
  endfunction

  // A number's tens digit is blank when it is zero
  function [14:0] tens_digit(input [4:0] v);
    tens_digit = (v < 5'd10) ? 15'd0 : digit(tens(v));
  endfunction

  // ---------------------------------------------------------------------
  // The character at each of the four places
  // ---------------------------------------------------------------------
  wire [1:0]  place;                  // the place the I2C side is sending

  wire [2:0]  ci   = pos + {1'b0, place};       // pos is 4 at most
  reg  [14:0] cur;                              // that place's pattern

  always @* begin
    if (!game_mode) cur = ch[ci];
    else
      case (place)
        2'd0:    cur = tens_digit(best);
        2'd1:    cur = digit(ones(best)) | 15'h4000;
        2'd2:    cur = tens_digit(score);
        default: cur = digit(ones(score));
      endcase
  end

  // ---------------------------------------------------------------------
  // I2C
  // ---------------------------------------------------------------------
  localparam P_START = 2'd0;          // SDA falls while SCL is high
  localparam P_BYTES = 2'd1;          // nine SCL periods per byte: eight bits, and the acknowledge
  localparam P_STOP  = 2'd2;          // SDA rises while SCL is high

  reg         run;                    // a transaction is going out
  reg  [1:0]  part;                   // which part of it
  reg  [1:0]  kind;                   // which of the four transactions
  reg  [5:0]  qc;                     // clocks into the quarter period
  reg  [1:0]  q;                      // quarter of the SCL period
  reg  [3:0]  byten;                  // byte of the transaction
  reg  [3:0]  bitn;                   // bit of the byte: 0 the first (most significant), 8 the acknowledge

  // The byte in hand
  wire [3:0]  dn      = byten - 4'd2;                         // which data byte, for bytes 2..9

  assign      place   = dn[2:1];                              // two bytes per place

  wire [7:0]  cmd     = (kind == 2'd0) ? 8'h21 : (kind == 2'd1) ? 8'h81 : 8'hEF;
  wire [7:0]  half    = dn[0] ? {1'b0, cur[14:8]} : cur[7:0];
  wire [7:0]  byte_v  = (byten == 4'd0) ? 8'hE0 :             // address 70h, write
                        (kind != 2'd3)  ? cmd   :
                        (byten == 4'd1) ? 8'h00 : half;       // display memory from address 0
  wire [3:0]  last    = (kind == 2'd3) ? 4'd9 : 4'd1;
  wire        bit_v   = bitn[3] ? 1'b1 : byte_v[3'd7 - bitn[2:0]];   // released for the acknowledge

  always @(posedge clk) begin
    if (!rst_n || !en) begin
      run   <= 1'b0;
      kind  <= 2'd0;
      scl   <= 1'b1;
      sda   <= 1'b1;
    end else if (!run) begin
      scl <= 1'b1;
      sda <= 1'b1;
      if (frame_tick) begin
        run   <= 1'b1;
        part  <= P_START;
        qc    <= 6'd0;
        q     <= 2'd0;
        byten <= 4'd0;
        bitn  <= 4'd0;
      end
    end else begin
      // The lines, from where the transaction is
      case (part)
        P_START: begin
          scl <= (q != 2'd3);
          sda <= (q < 2'd2);
        end
        P_BYTES: begin
          scl <= (q == 2'd1 || q == 2'd2);
          sda <= bit_v;
        end
        default: begin
          scl <= (q != 2'd0);
          sda <= (q >= 2'd2);
        end
      endcase

      // On through the quarters, bits, bytes and parts
      if (qc != QUARTER) qc <= qc + 6'd1;
      else begin
        qc <= 6'd0;
        q  <= q + 2'd1;
        if (q == 2'd3) begin
          case (part)
            P_START: part <= P_BYTES;
            P_BYTES: begin
              if (bitn == 4'd8) begin
                bitn <= 4'd0;
                if (byten == last) part <= P_STOP;
                else byten <= byten + 4'd1;
              end else bitn <= bitn + 4'd1;
            end
            default: begin
              run  <= 1'b0;
              kind <= kind + 2'd1;
            end
          endcase
        end
      end
    end
  end

endmodule

`default_nettype wire
