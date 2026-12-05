// SPDX-License-Identifier: Apache-2.0
//
// tv_game: a memory game played by voice.
//
// The chip shows a sequence of colors, one LED and one tone at a time, and
// the player says the sequence back.  Each round the sequence is one color
// longer.  "On" starts a game and "off" ends one.
//
//   - A wrong color ends the game: a low buzz, then the score (the number of
//     rounds completed) on the five LEDs in binary.
//   - Saying nothing does not: the recognizer misses words far more often
//     than it mistakes one for another, so a word that was not heard is just
//     said again.
//   - The same color can come twice in a row.  The recognizer accepts a
//     repeated word only after a pause, so the player waits for the LED to
//     flash before saying it again.
//
// The game does not know the words.  It is told what the flash header says
// the accepted class does to the LEDs (`act_op`, `act_mask`):
//
//     turn on one of LEDs 0, 2, 3, 4      a color (red, blue, yellow, white
//                                         with the color words; LED 1, green,
//                                         is not in the game)
//     show exactly all five               "on": start
//     show exactly none                   "off": stop
//
// so a different word set plays it too.
//
// The sequence is not stored.  A 32-bit LFSR that never stops, stirred every
// clock by a bit of the network's arithmetic and by the microphone's data,
// is copied as the game's seed when "on" is heard; the sequence is replayed
// from the seed, eight LFSR steps per color.
//
// The tones (and the microphone hearing them): tones sound only while the
// chip shows the sequence and at the end of a game, never while it listens,
// and the game takes no notice of the recognizer until 0.6 s after the last
// tone.
`default_nettype none

module tv_game (
    input  wire       clk,
    input  wire       rst_n,         // synchronous, active low
    input  wire       en,            // game mode

    input  wire       frame_tick,    // one clock every 20 ms: the game's time

    // The word just accepted, as the flash header describes it
    input  wire       act_valid,     // one clock
    input  wire [1:0] act_op,
    input  wire [4:0] act_mask,

    // Something unpredictable, for the random numbers
    input  wire       noise,

    // For a display: rounds completed in this game (it stays after the game
    // until the next one starts), and the most in any game since reset
    output reg  [4:0] score,
    output reg  [4:0] best,

    output reg  [4:0] leds,
    output reg        tone           // a square wave for a buzzer
);

  // ---------------------------------------------------------------------
  // Times, in frames of 20 ms
  // ---------------------------------------------------------------------
  localparam [7:0] T_SHOW_ON  = 8'd20;    // a color of the sequence
  localparam [7:0] T_SHOW_OFF = 8'd6;     // the gap after it
  localparam [7:0] T_GUARD    = 8'd30;    // after the last tone, before listening
  localparam [7:0] T_FLASH    = 8'd10;    // the LED of a color that was heard
  localparam [7:0] T_ROUND    = 8'd25;    // between rounds
  localparam [7:0] T_LOSE     = 8'd50;    // the buzz
  localparam [7:0] T_WIN      = 8'd64;    // the fanfare
  localparam [7:0] T_SCORE    = 8'd150;   // the score

  // The longest sequence: after it the game is won
  localparam [4:0] LEN_MAX    = 5'd31;

  // ---------------------------------------------------------------------
  // Tones: half a period, in clocks of 16.384 MHz
  // ---------------------------------------------------------------------
  localparam [16:0] H_RED    = 17'd26426;   // 310 Hz
  localparam [16:0] H_BLUE   = 17'd39196;   // 209 Hz
  localparam [16:0] H_YELLOW = 17'd32508;   // 252 Hz
  localparam [16:0] H_WHITE  = 17'd19740;   // 415 Hz
  localparam [16:0] H_LOSE   = 17'd74473;   // 110 Hz

  // ---------------------------------------------------------------------
  // States
  // ---------------------------------------------------------------------
  localparam G_IDLE     = 4'd0;    // waiting for "on"
  localparam G_BEGIN    = 4'd1;    // start replaying the sequence from the seed
  localparam G_STEP     = 4'd2;    // the next color of the sequence
  localparam G_SHOW_ON  = 4'd3;    // showing a color
  localparam G_SHOW_OFF = 4'd4;    // the gap after it
  localparam G_GUARD    = 4'd5;    // silence before listening
  localparam G_LISTEN   = 4'd6;    // waiting for the player's next color
  localparam G_ROUND    = 4'd7;    // the round was right
  localparam G_LOSE     = 4'd8;    // the buzz
  localparam G_WIN      = 4'd9;    // the fanfare
  localparam G_SCORE    = 4'd10;   // the score

  // ---------------------------------------------------------------------
  // Registers
  // ---------------------------------------------------------------------
  reg  [3:0]  gs;                     // state
  reg         listen;                 // the sequence is being listened to (else shown)
  reg  [4:0]  len;                    // length of the sequence in this round
  reg  [4:0]  idx;                    // color in hand, 0 .. len - 1
  reg  [7:0]  t;                      // frames left in the state
  reg  [7:0]  flash_t;                // frames left of the flash of a heard color
  reg  [1:0]  flash_c;                // its color

  reg  [31:0] rnd;                    // the LFSR that never stops
  reg  [31:0] seed;                   // the game's seed
  reg  [31:0] play;                   // the LFSR that replays the sequence
  reg  [3:0]  sc;                     // LFSR steps left before the next color
  reg  [1:0]  cur;                    // the color in hand

  reg  [16:0] tc;                     // tone: clocks into the half period
  reg  [16:0] half;                   // tone: the half period
  reg         tone_on;

  // ---------------------------------------------------------------------
  // Random numbers: x^32 + x^22 + x^2 + x + 1
  // ---------------------------------------------------------------------
  function [31:0] lfsr(input [31:0] v);
    lfsr = {v[30:0], v[31] ^ v[21] ^ v[1] ^ v[0]};
  endfunction

  // The next color: the LFSR's low two bits
  wire [1:0] next_col  = play[1:0];

  // ---------------------------------------------------------------------
  // The word just accepted
  // ---------------------------------------------------------------------
  wire       said_on    = act_valid && act_op == 2'd2 && act_mask == 5'b11111;
  wire       said_off   = act_valid && act_op == 2'd2 && act_mask == 5'b00000;
  wire       said_color = act_valid && act_op == 2'd0 &&
                          (act_mask == 5'b00001 || act_mask == 5'b00100 ||
                           act_mask == 5'b01000 || act_mask == 5'b10000);

  // Colors are numbered 0 red (LED 0), 1 blue (LED 2), 2 yellow (LED 3),
  // 3 white (LED 4)
  wire [1:0] said       = act_mask[2] ? 2'd1 : act_mask[3] ? 2'd2 : act_mask[4] ? 2'd3 : 2'd0;

  function [4:0] led_of(input [1:0] c);
    case (c)
      2'd0:    led_of = 5'b00001;
      2'd1:    led_of = 5'b00100;
      2'd2:    led_of = 5'b01000;
      default: led_of = 5'b10000;
    endcase
  endfunction

  function [16:0] half_of(input [1:0] c);
    case (c)
      2'd0:    half_of = H_RED;
      2'd1:    half_of = H_BLUE;
      2'd2:    half_of = H_YELLOW;
      default: half_of = H_WHITE;
    endcase
  endfunction

  // ---------------------------------------------------------------------
  // The LEDs and which tone, from the state
  // ---------------------------------------------------------------------
  always @* begin
    leds    = 5'b00000;
    tone_on = 1'b0;
    half    = H_RED;
    case (gs)

      // A light running round the four colors
      G_IDLE: leds = led_of(t[5:4]);

      G_SHOW_ON: begin
        leds    = led_of(cur);
        tone_on = 1'b1;
        half    = half_of(cur);
      end

      // The color just heard, briefly
      G_STEP, G_LISTEN, G_ROUND: if (listen && flash_t != 8'd0) leds = led_of(flash_c);

      // All five blinking, with the buzz
      G_LOSE: begin
        leds    = {5{t[2]}};
        tone_on = 1'b1;
        half    = H_LOSE;
      end

      // The four colors in turn, with their tones
      G_WIN: begin
        leds    = led_of(t[3:2]);
        tone_on = 1'b1;
        half    = half_of(t[3:2]);
      end

      // Rounds completed, in binary
      G_SCORE: leds = len - 5'd1;

      default: ;
    endcase
  end

  // ---------------------------------------------------------------------
  // The tone: a square wave of the chosen half period
  // ---------------------------------------------------------------------
  always @(posedge clk) begin
    if (!rst_n || !tone_on) begin
      tc   <= 17'd0;
      tone <= 1'b0;
    end else if (tc >= half - 17'd1) begin
      tc   <= 17'd0;
      tone <= ~tone;
    end else tc <= tc + 17'd1;
  end

  // ---------------------------------------------------------------------
  // The game
  // ---------------------------------------------------------------------
  always @(posedge clk) begin

    // The LFSR that never stops, stirred by the sound.  It must not be zero.
    if (!rst_n || rnd == 32'd0) rnd <= 32'h1;
    else rnd <= lfsr(rnd) ^ {31'd0, noise};

    if (!rst_n || !en) begin
      gs      <= G_IDLE;
      listen  <= 1'b0;
      len     <= 5'd1;
      idx     <= 5'd0;
      t       <= 8'd0;
      flash_t <= 8'd0;
      score   <= 5'd0;
    end else begin

      // The flash of a heard color runs out by itself
      if (frame_tick && flash_t != 8'd0) flash_t <= flash_t - 8'd1;

      case (gs)

        // The running light; "on" starts a game with a new seed
        G_IDLE: begin
          if (frame_tick) t <= t + 8'd1;
          if (said_on) begin
            seed   <= rnd;
            len    <= 5'd1;
            score  <= 5'd0;
            listen <= 1'b0;
            gs     <= G_BEGIN;
          end
        end

        // From the start of the sequence, to show it or to listen to it
        G_BEGIN: begin
          idx  <= 5'd0;
          play <= seed;
          sc   <= 4'd8;
          gs   <= G_STEP;
        end

        // Eight steps of the LFSR, then the color
        G_STEP: begin
          if (sc != 4'd0) begin
            play <= lfsr(play);
            sc   <= sc - 4'd1;
          end else begin
            cur  <= next_col;
            t    <= T_SHOW_ON;
            gs   <= listen ? G_LISTEN : G_SHOW_ON;
          end
        end

        G_SHOW_ON: if (frame_tick) begin
          if (t == 8'd1) begin
            t  <= T_SHOW_OFF;
            gs <= G_SHOW_OFF;
          end else t <= t - 8'd1;
        end

        // After the last color the tones stop and the microphone settles
        G_SHOW_OFF: if (frame_tick) begin
          if (t == 8'd1) begin
            if (idx + 5'd1 == len) begin
              t  <= T_GUARD;
              gs <= G_GUARD;
            end else begin
              idx <= idx + 5'd1;
              sc  <= 4'd8;
              gs  <= G_STEP;
            end
          end else t <= t - 8'd1;
        end

        G_GUARD: if (frame_tick) begin
          if (t == 8'd1) begin
            listen <= 1'b1;
            gs     <= G_BEGIN;
          end else t <= t - 8'd1;
        end

        // The right color: on to the next, or the round is done.  A wrong
        // one: the game is over.  Anything else, and silence, changes nothing.
        G_LISTEN: if (said_color) begin
          if (said == cur) begin
            flash_c <= said;
            flash_t <= T_FLASH;
            if (idx + 5'd1 == len) begin
              score <= len;
              if (len > best) best <= len;
              t     <= T_ROUND;
              gs    <= G_ROUND;
            end else begin
              idx <= idx + 5'd1;
              sc  <= 4'd8;
              gs  <= G_STEP;
            end
          end else begin
            t  <= T_LOSE;
            gs <= G_LOSE;
          end
        end

        // One color more, or, after the longest sequence, the game is won
        G_ROUND: if (frame_tick) begin
          if (t == 8'd1) begin
            listen <= 1'b0;
            if (len == LEN_MAX) begin
              len <= 5'd0;                      // shows as 31 in the score
              t   <= T_WIN;
              gs  <= G_WIN;
            end else begin
              len <= len + 5'd1;
              gs  <= G_BEGIN;
            end
          end else t <= t - 8'd1;
        end

        G_LOSE, G_WIN: if (frame_tick) begin
          if (t == 8'd1) begin
            t  <= T_SCORE;
            gs <= G_SCORE;
          end else t <= t - 8'd1;
        end

        // The score stays for three seconds; "on" starts again at once
        G_SCORE: begin
          if (frame_tick) begin
            if (t == 8'd1) gs <= G_IDLE;
            else t <= t - 8'd1;
          end
          if (said_on) begin
            seed   <= rnd;
            len    <= 5'd1;
            score  <= 5'd0;
            listen <= 1'b0;
            gs     <= G_BEGIN;
          end
        end

        default: gs <= G_IDLE;
      endcase

      // "Off" ends a game wherever it is
      if (said_off) begin
        gs     <= G_IDLE;
        listen <= 1'b0;
      end
    end

    // The best score lasts until reset, not until game mode is left
    if (!rst_n) best <= 5'd0;
  end

endmodule

`default_nettype wire
