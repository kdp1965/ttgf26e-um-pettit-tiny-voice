// SPDX-License-Identifier: Apache-2.0
//
// tv_pixels: a chain of WS2812 pixels on one pin.  Three ways of using it,
// chosen by the flash header and the game mode pin:
//
//   Five pixels (`seven` low).  Pixel n is LED n, dark when the LED is off,
//   in the color the header gives that LED: per LED two bits for each of
//   red, green and blue (0 off, 1 a quarter, 2 half, 3 all) of that color's
//   level, a byte in the header too.
//
//   Seven pixels, in the game.  The pixels go round three sides of a board,
//   so the four corners are pixels 0, 2, 4 and 6: those show the game's
//   four LEDs (0, 3, 2, 4: red, yellow, blue and white with the color
//   words), in the same colors as above.  Pixel 3 shows LED 1.  Pixels 1
//   and 5 are lit, in LED 0's color, only when all five LEDs are: so that
//   at the end of a game the whole chain blinks.
//
//   Seven pixels, not in the game: painting.  Every accepted word that has
//   a color in the flash (red, green and blue, a byte each) puts that color
//   on the next pixel, the first to the seventh and then the first again.
//   A word whose action is "show no LEDs" ("off") makes them all dark and
//   starts again at the first.  A program (see tv_engine.v) can give any
//   of these pixels, or all of them, a color.
//
// The whole chain is sent again every frame (20 ms): 24 bits a pixel, green
// byte first, most significant bit first, and then the line stays low until
// the next frame, which is the chain's reset.
//
// A bit is 20 clocks (1.22 us at 16.384 MHz): high for 5 clocks (305 ns) for
// a 0 and for 13 clocks (793 ns) for a 1.
`default_nettype none

module tv_pixels (
    input  wire        clk,
    input  wire        rst_n,         // synchronous, active low
    input  wire        en,            // the pixels are in use
    input  wire        frame_tick,    // one clock every 20 ms: send the chain
    input  wire        seven,         // seven pixels (else five)
    input  wire        game_mode,
    input  wire [4:0]  leds,
    input  wire [7:0]  lvl_r,         // the levels of red, green and blue
    input  wire [7:0]  lvl_g,
    input  wire [7:0]  lvl_b,
    input  wire [29:0] pal,           // six bits per LED: [1:0] red, [3:2] green, [5:4] blue

    // Painting (seven pixels, not in game mode)
    input  wire        paint,         // one clock: the next pixel takes this color
    input  wire [23:0] paint_rgb,     // {red, green, blue}
    input  wire        clear,         // one clock: all dark, and start again at the first pixel
    input  wire        pset,          // one clock: pixel pset_n (7: all of them) takes paint_rgb
    input  wire [2:0]  pset_n,

    output reg         dout           // to the first pixel's data input
);

  // ---------------------------------------------------------------------
  // Bit timing, in clocks
  // ---------------------------------------------------------------------
  localparam [4:0] T_BIT  = 5'd20;    // the whole bit
  localparam [4:0] T_ZERO = 5'd5;     // high time of a 0
  localparam [4:0] T_ONE  = 5'd13;    // high time of a 1

  // ---------------------------------------------------------------------
  // The painted pixels
  // ---------------------------------------------------------------------
  reg  [23:0] px [0:6];               // {red, green, blue} of each
  reg  [2:0]  ptr;                    // the pixel the next color goes to

  integer i;

  always @(posedge clk) begin
    if (!rst_n || clear) begin
      for (i = 0; i < 7; i = i + 1) px[i] <= 24'd0;
      ptr <= 3'd0;
    end else if (paint) begin
      px[ptr] <= paint_rgb;
      ptr     <= (ptr == 3'd6) ? 3'd0 : ptr + 3'd1;
    end else if (pset) begin
      for (i = 0; i < 7; i = i + 1)
        if (pset_n == 3'd7 || pset_n == i[2:0]) px[i] <= paint_rgb;
    end
  end

  // ---------------------------------------------------------------------
  // Registers of the sender
  // ---------------------------------------------------------------------
  reg         run;                    // the chain is being sent
  reg  [4:0]  snap;                   // the LEDs as they were at the frame's start
  reg  [4:0]  cnt;                    // clocks into the bit
  reg  [2:0]  bitn;                   // bit of the byte, 0 the first (most significant)
  reg  [1:0]  byten;                  // 0 green, 1 red, 2 blue
  reg  [2:0]  pix;                    // pixel

  // ---------------------------------------------------------------------
  // The bit in hand
  // ---------------------------------------------------------------------

  // Which LED the pixel shows.  Five pixels: pixel n is LED n.  Seven, in
  // the game: the corners (0, 2, 4, 6) are LEDs 0, 3, 2, 4 (red, yellow,
  // blue, white with the color words) and pixel 3 is LED 1; 1 and 5 are
  // lit with all five LEDs, in LED 0's color.
  reg  [2:0]  led;                    // 6: all of them

  always @* begin
    if (!seven) led = pix;
    else
      case (pix)
        3'd0:    led = 3'd0;
        3'd2:    led = 3'd3;
        3'd3:    led = 3'd1;
        3'd4:    led = 3'd2;
        3'd6:    led = 3'd4;
        default: led = 3'd6;
      endcase
  end

  wire        lit     = (led == 3'd6) ? (&snap) : snap[led];

  // The LED's six bits, and of those the two of the byte in hand
  wire [5:0]  color   = (led == 3'd0 || led == 3'd6) ? pal[5:0] : (led == 3'd1) ? pal[11:6] :
                        (led == 3'd2) ? pal[17:12] : (led == 3'd3) ? pal[23:18] : pal[29:24];
  wire [1:0]  part    = (byten == 2'd0) ? color[3:2] : (byten == 2'd1) ? color[1:0] : color[5:4];

  // The byte: none, a quarter, half or all of the color's level
  wire [7:0]  level   = (byten == 2'd0) ? lvl_g : (byten == 2'd1) ? lvl_r : lvl_b;
  wire [7:0]  value   = !lit           ? 8'd0                :
                        (part == 2'd0) ? 8'd0                :
                        (part == 2'd1) ? {2'b00, level[7:2]} :
                        (part == 2'd2) ? {1'b0,  level[7:1]} : level;

  // Or, painting: the pixel's own color
  wire [23:0] own     = px[pix];
  wire [7:0]  painted = (byten == 2'd0) ? own[15:8] : (byten == 2'd1) ? own[23:16] : own[7:0];

  wire        painting = seven && !game_mode;
  wire [7:0]  byte_v   = painting ? painted : value;
  wire        one      = byte_v[3'd7 - bitn];
  wire [2:0]  last_pix = seven ? 3'd6 : 3'd4;

  always @(posedge clk) begin
    if (!rst_n || !en) begin
      run  <= 1'b0;
      dout <= 1'b0;
    end else if (!run) begin
      dout <= 1'b0;
      if (frame_tick) begin
        run   <= 1'b1;
        snap  <= leds;
        cnt   <= 5'd0;
        bitn  <= 3'd0;
        byten <= 2'd0;
        pix   <= 3'd0;
      end
    end else begin
      dout <= cnt < (one ? T_ONE : T_ZERO);

      // On through the bits, bytes and pixels
      if (cnt != T_BIT - 5'd1) cnt <= cnt + 5'd1;
      else begin
        cnt  <= 5'd0;
        bitn <= bitn + 3'd1;
        if (bitn == 3'd7) begin
          if (byten != 2'd2) byten <= byten + 2'd1;
          else begin
            byten <= 2'd0;
            if (pix == last_pix) run <= 1'b0;
            else pix <= pix + 3'd1;
          end
        end
      end
    end
  end

endmodule

`default_nettype wire
