// SPDX-License-Identifier: Apache-2.0
// The audio front end of tv/frontend.py: an I2S microphone in, 16 band levels
// out every 20 ms.
//
// The clock is 16.384 MHz: 1024 clocks per 16 kHz sample.  `ph` counts them.
// SCK is clk/16 and WS is clk/1024, so a sample is 64 SCK periods, and the
// microphone sends its left-channel word MSB first from the second period.
// The 16 most significant bits are kept.
//
// The state of the 16 band filters lives in the shared RAM, 9 bytes a band:
// two filter values (3 bytes each, A and B) and the level sum (3 bytes).
// Every sample, for each band in turn: read the 9 bytes, compute, and write back the new filter value over the older of A and B
// (`par` says which that is) and the sum.  The RAM is used in the clocks the
// network engine leaves free, so every access waits for `m_grant`.
//
// The three products of a filter step are each built in four clocks, one
// 4-bit digit of the coefficient at a time from the top (p = 16 p + a * digit),
// which keeps the multiplier small and its path short.
`default_nettype none

module tv_frontend (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       sd,          // microphone data
    output wire       sck,
    output wire       ws,
    // the RAM, as a client that may have to wait
    output reg        m_req,
    output reg        m_we,
    output reg  [9:0] m_addr,
    output reg  [7:0] m_wdata,
    input  wire       m_grant,
    input  wire [7:0] m_rdata,     // valid the clock after a granted read
    input  wire [9:0] feat_base,   // where this frame's 16 levels go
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
  localparam F_IDLE = 4'd0, F_RD = 4'd1, F_MUL = 4'd2, F_ADD = 4'd3, F_LOAD = 4'd4,
             F_M4 = 4'd6, F_M5 = 4'd7, F_M6 = 4'd8, F_WR = 4'd9, F_NEXT = 4'd10;
  reg [1:0] pi, dg;                    // which product, which digit
  reg [3:0] st;
  reg [3:0] band, idx;
  reg rd_pend;
  reg [71:0] sv;                       // the band's 9 bytes
  reg signed [37:0] p, sum;
  reg signed [21:0] ynew;
  reg [23:0] accn;
  reg [7:0] level;
  reg par;
  reg [8:0] samp;
  wire last = (samp == 9'd319);

  wire signed [21:0] ya = sv[21:0];
  wire signed [21:0] yb = sv[45:24];
  wire [23:0] acc = sv[71:48];
  wire signed [21:0] y1 = par ? yb : ya;
  wire signed [21:0] y2 = par ? ya : yb;

  wire signed [16:0] dx = x - x2;
  wire signed [21:0] d = $signed({dx, 4'b0000});
  // the operands of the product in hand, registered: F_LOAD fills them
  reg signed [21:0] ma;
  reg [15:0] mb;                       // shifts left one digit per step
  wire signed [4:0] sdigit = {(dg == 2'd3) & mb[15], mb[15:12]};    // only the top digit is signed
  wire signed [26:0] part = ma * sdigit;
  wire signed [37:0] p_next = (p <<< 4) + part;
  wire [21:0] absy = ynew[21] ? (~ynew + 22'd1) : ynew;

  // log2 in 1/8 octave steps: 8 * (position of the leading one) + the next three bits
  reg [4:0] e;
  reg [23:0] norm;
  reg [7:0] lv;
  integer k;
  always @* begin
    e = 5'd0;
    for (k = 0; k < 24; k = k + 1) if (accn[k]) e = k[4:0];
    norm = accn << (5'd23 - e);
    lv = {e, norm[22:20]};
    if (accn == 24'd0 || lv < 8'd48) lv = 8'd0;
    else lv = lv - 8'd48;
  end

  // ---- RAM accesses ----
  wire [9:0] base = TV_FE_BASE + {3'd0, band, 3'd0} + {6'd0, band};       // 9 bytes a band
  wire [23:0] ynew24 = {{2{ynew[21]}}, ynew};
  wire [23:0] acc_wr = last ? 24'd0 : accn;
  wire [3:0] wr_n = last ? 4'd7 : 4'd6;
  always @* begin
    m_req = 1'b0; m_we = 1'b0; m_addr = base + {6'd0, idx}; m_wdata = 8'd0;
    if (st == F_RD && idx < 4'd9) m_req = 1'b1;
    if (st == F_WR && idx < wr_n) begin
      m_req = 1'b1; m_we = 1'b1;
      case (idx)
        4'd0: begin m_addr = base + (par ? 10'd0 : 10'd3); m_wdata = ynew24[7:0]; end
        4'd1: begin m_addr = base + (par ? 10'd1 : 10'd4); m_wdata = ynew24[15:8]; end
        4'd2: begin m_addr = base + (par ? 10'd2 : 10'd5); m_wdata = ynew24[23:16]; end
        4'd3: begin m_addr = base + 10'd6; m_wdata = acc_wr[7:0]; end
        4'd4: begin m_addr = base + 10'd7; m_wdata = acc_wr[15:8]; end
        4'd5: begin m_addr = base + 10'd8; m_wdata = acc_wr[23:16]; end
        default: begin m_addr = feat_base + {6'd0, band}; m_wdata = level; end
      endcase
    end
  end

  always @(posedge clk) begin
    frame_tick <= 1'b0;
    rd_pend <= 1'b0;
    if (!rst_n) begin
      x <= 16'sd0; x1 <= 16'sd0; x2 <= 16'sd0;
      samp <= 9'd0; par <= 1'b0; st <= F_IDLE;
    end else begin
      if (ph == {6'd17, 4'd8}) x <= sr;
      if (rd_pend) sv <= {m_rdata, sv[71:8]};
      case (st)
        F_IDLE: if (ph == {6'd18, 4'd0}) begin band <= 4'd0; idx <= 4'd0; st <= F_RD; end
        F_RD: begin
          if (m_req && m_grant) begin idx <= idx + 4'd1; rd_pend <= 1'b1; end
          if (idx == 4'd9 && !rd_pend) begin
            pi <= 2'd0; dg <= 2'd3; p <= 38'sd0; sum <= 38'sd8192; st <= F_LOAD;
          end
        end
        F_LOAD: begin
          ma <= (pi == 2'd0) ? d : (pi == 2'd1) ? y1 : y2;
          mb <= tv_coef(band, pi);
          st <= F_MUL;
        end
        F_MUL: begin
          p <= p_next;
          mb <= {mb[11:0], 4'h0};
          dg <= dg - 2'd1;
          if (dg == 2'd0) st <= F_ADD;
        end
        F_ADD: begin
          sum <= sum + p;
          p <= 38'sd0; dg <= 2'd3; pi <= pi + 2'd1;
          st <= (pi == 2'd2) ? F_M4 : F_LOAD;
        end
        F_M4: begin ynew <= sum[35:14]; st <= F_M5; end
        F_M5: begin accn <= acc + {6'd0, absy[21:4]}; st <= F_M6; end
        F_M6: begin level <= lv; idx <= 4'd0; st <= F_WR; end
        F_WR: begin
          if (m_req && m_grant) idx <= idx + 4'd1;
          if (idx == wr_n) st <= F_NEXT;
        end
        F_NEXT: begin
          idx <= 4'd0;
          if (band == 4'd15) begin
            st <= F_IDLE;
            x2 <= x1; x1 <= x; par <= ~par;
            samp <= last ? 9'd0 : samp + 9'd1;
            frame_tick <= last;
          end else begin
            band <= band + 4'd1;
            st <= F_RD;
          end
        end
        default: st <= F_IDLE;
      endcase
    end
  end
endmodule
`default_nettype wire
