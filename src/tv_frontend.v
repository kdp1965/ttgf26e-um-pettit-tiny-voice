// SPDX-License-Identifier: Apache-2.0
// The audio front end of tv/frontend.py: an I2S microphone in, 16 band levels
// out every 20 ms.
//
// The clock is 16.384 MHz: 1024 clocks per 16 kHz sample.  `ph` counts them.
// SCK is clk/16 and WS is clk/1024, so a sample is 64 SCK periods, and the
// microphone sends its left-channel word MSB first from the second period.
// The 16 most significant bits are kept.
//
// In the second half of the sample period the 16 band filters are computed
// one after the other, four clocks each, with one multiplier.  Their state
// (two filter values and the level sum per band) is a ring of registers that
// turns by one band every four clocks.
`default_nettype none

module tv_frontend (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       sd,          // microphone data
    output wire       sck,
    output wire       ws,
    output reg        feat_we,     // one band level of the frame that just ended
    output reg  [3:0] feat_idx,
    output reg  [7:0] feat_data,
    output reg        frame_tick   // all 16 levels of a frame have been written
);
  `include "net_params.vh"

  reg [9:0] ph;
  always @(posedge clk)
    if (!rst_n) ph <= 10'd0;
    else ph <= ph + 10'd1;
  assign sck = ph[3];
  assign ws  = ph[9];

  // ---- the sample ----
  wire [5:0] slot = ph[9:4];
  reg [15:0] sr;
  reg signed [15:0] x, x1, x2;
  always @(posedge clk)
    if (ph[3:0] == 4'd7 && slot >= 6'd1 && slot <= 6'd16) sr <= {sr[14:0], sd};

  // ---- the filters ----
  wire       busy = (ph[9:6] == 4'b1000);       // ph 512..575
  wire [3:0] band = ph[5:2];
  wire [1:0] step = ph[1:0];

  reg signed [21:0] y1[0:15];
  reg signed [21:0] y2[0:15];
  reg        [24:0] acc[0:15];
  reg signed [37:0] sum;
  reg  [8:0] samp;
  wire       last = (samp == 9'd319);

  wire signed [16:0] dx = x - x2;
  wire signed [21:0] d = $signed({dx, 4'b0000});
  reg  signed [21:0] ma;
  always @* begin
    case (step)
      2'd0: ma = d;
      2'd1: ma = y1[0];
      default: ma = y2[0];
    endcase
  end
  wire signed [15:0] mb = tv_coef(band, step);
  wire signed [37:0] prod = ma * mb;

  wire signed [21:0] y = sum[35:14];
  wire [21:0] absy = y[21] ? (~y + 22'd1) : y;
  wire [24:0] acc_n = acc[0] + {7'd0, absy[21:4]};

  // log2 in 1/8 octave steps: 8 * (position of the leading one) + the next three bits
  reg [4:0] e;
  reg [24:0] norm;
  reg [7:0] level;
  integer k;
  always @* begin
    e = 5'd0;
    for (k = 0; k < 25; k = k + 1) if (acc_n[k]) e = k[4:0];
    norm = acc_n << (5'd24 - e);
    level = {e, norm[23:21]};
    if (acc_n == 25'd0 || level < 8'd48) level = 8'd0;
    else level = level - 8'd48;
  end

  integer i;
  always @(posedge clk) begin
    feat_we <= 1'b0;
    frame_tick <= 1'b0;
    if (!rst_n) begin
      x <= 16'sd0; x1 <= 16'sd0; x2 <= 16'sd0;
      samp <= 9'd0;
      // the ring is cleared by turning it with zeros going in, which needs
      // reset to last at least 16 clocks and costs no reset logic per register
      for (i = 0; i < 15; i = i + 1) begin
        y1[i] <= y1[i+1]; y2[i] <= y2[i+1]; acc[i] <= acc[i+1];
      end
      y1[15] <= 22'sd0; y2[15] <= 22'sd0; acc[15] <= 25'd0;
    end else begin
      if (ph == {6'd17, 4'd8}) x <= sr;
      if (busy) begin
        case (step)
          2'd0: sum <= prod + 38'sd8192;
          2'd1, 2'd2: sum <= sum + prod;
          default: begin
            for (i = 0; i < 15; i = i + 1) begin
              y1[i] <= y1[i+1]; y2[i] <= y2[i+1]; acc[i] <= acc[i+1];
            end
            y1[15] <= y;
            y2[15] <= y1[0];
            acc[15] <= last ? 25'd0 : acc_n;
            if (last) begin
              feat_we <= 1'b1;
              feat_idx <= band;
              feat_data <= level;
            end
          end
        endcase
      end
      if (ph == 10'd576) begin
        x2 <= x1;
        x1 <= x;
        samp <= last ? 9'd0 : samp + 9'd1;
      end
      if (ph == 10'd578 && samp == 9'd0) frame_tick <= 1'b1;   // the sample after `last`
    end
  end
endmodule
`default_nettype wire
