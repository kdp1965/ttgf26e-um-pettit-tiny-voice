// SPDX-License-Identifier: Apache-2.0
//
// tv_pixels: the five LEDs as a chain of five WS2812 pixels, each in a color
// of its own.
//
// Pixel n is LED n, and is dark when its LED is off.  Its color comes from
// the flash header: per pixel, two bits for each of red, green and blue (0
// off, 1 a quarter, 2 half, 3 all), of that color's level, which is a byte
// in the header too.  So the brightness, the balance between the three (a
// pixel's colors are not equally bright for the same number) and the colors
// all come with the weights.  With the color words the pixels are red,
// green, blue, yellow and white.  The whole chain is sent again every
// frame (20 ms): 5 pixels of 24 bits, green byte first, most significant bit
// first, and then the line stays low until the next frame, which is the
// chain's reset.
//
// A bit is 20 clocks (1.22 us at 16.384 MHz): high for 5 clocks (305 ns) for
// a 0 and for 13 clocks (793 ns) for a 1.
`default_nettype none

module tv_pixels (
    input  wire       clk,
    input  wire       rst_n,         // synchronous, active low
    input  wire       en,            // the pixels are in use
    input  wire       frame_tick,    // one clock every 20 ms
    input  wire [4:0] leds,
    input  wire [7:0] lvl_r,         // the levels of red, green and blue
    input  wire [7:0] lvl_g,
    input  wire [7:0] lvl_b,
    input  wire [29:0] pal,          // six bits per pixel: [1:0] red, [3:2] green, [5:4] blue
    output reg        dout           // to the first pixel's data input
);

  // ---------------------------------------------------------------------
  // Bit timing, in clocks
  // ---------------------------------------------------------------------
  localparam [4:0] T_BIT  = 5'd20;    // the whole bit
  localparam [4:0] T_ZERO = 5'd5;     // high time of a 0
  localparam [4:0] T_ONE  = 5'd13;    // high time of a 1

  // ---------------------------------------------------------------------
  // Registers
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

  // The pixel's six bits, and of those the two of the byte in hand
  wire [5:0]  color   = (pix == 3'd0) ? pal[5:0]   : (pix == 3'd1) ? pal[11:6]  :
                        (pix == 3'd2) ? pal[17:12] : (pix == 3'd3) ? pal[23:18] : pal[29:24];
  wire [1:0]  part    = (byten == 2'd0) ? color[3:2] : (byten == 2'd1) ? color[1:0] : color[5:4];

  // The byte: none, a quarter, half or all of the color's level
  wire [7:0]  level   = (byten == 2'd0) ? lvl_g : (byten == 2'd1) ? lvl_r : lvl_b;
  wire [7:0]  value   = (part == 2'd0) ? 8'd0                :
                        (part == 2'd1) ? {2'b00, level[7:2]} :
                        (part == 2'd2) ? {1'b0,  level[7:1]} : level;
  wire        one     = snap[pix] && value[3'd7 - bitn];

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
            if (pix == 3'd4) run <= 1'b0;
            else pix <= pix + 3'd1;
          end
        end
      end
    end
  end

endmodule

`default_nettype wire
