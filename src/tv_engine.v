// SPDX-License-Identifier: Apache-2.0
// The network of tv/hw.py's Stream: every frame, each layer that has a new
// input column computes one output column.  Per output: the bias and then
// the weights come from the flash stream, one byte every four clocks, and
// each weight is multiplied by an input byte read from the RAM.
//
// The RAM is shared with the front end.  The engine asks for it (`r_req`)
// only in the clock before a flash byte arrives, to read, and when it writes
// an output; the front end has every other clock.
`default_nettype none

module tv_engine (
    input  wire        clk,
    input  wire        rst_n,
    // with the front end
    output wire [9:0]  feat_base,   // where the next frame's band levels go
    input  wire        frame_tick,
    // the flash stream
    output reg         f_start,
    output reg  [23:0] f_addr,
    output reg         f_stop,
    input  wire        f_pre,
    input  wire        f_valid,
    input  wire [7:0]  f_data,
    // the RAM (synchronous read: r_rdata follows a read by one clock and then holds)
    output wire        r_req,
    output reg  [9:0]  r_addr,
    output reg         r_we,
    output reg  [7:0]  r_wdata,
    input  wire [7:0]  r_rdata,
    // the result
    output reg  [4:0]  leds,
    output reg         heard
);
  `include "net_params.vh"

  localparam S_IDLE = 4'd0, S_CHECK = 4'd1, S_START = 4'd2, S_BIAS0 = 4'd3, S_BIAS1 = 4'd4,
             S_W = 4'd5, S_OUT = 4'd6, S_FIN = 4'd7, S_ADV = 4'd8, S_DECIDE = 4'd9, S_WAIT = 4'd10;
  reg [3:0] st;
  reg [2:0] L;
  reg [6:0] o, ch;
  reg [1:0] tap;
  reg signed [23:0] acc;
  reg [7:0] blo;
  reg [1:0] wp[0:7];
  reg [7:0] par;
  reg pend;
  reg [7:0] pend_val;
  reg [6:0] pend_o;
  reg signed [23:0] score[0:8];
  reg signed [23:0] bg, kw;
  reg [3:0] kwi;
  reg armed;
  reg [3:0] lastk;                    // the last word accepted
  reg [7:0] w_r, a_r;                 // a weight and its input, one clock before they are added
  reg mac;

  wire [2:0] Ln = L + 3'd1;
  wire last_layer = (L == TV_NL - 1);
  wire k3 = tv_k3(L);
  wire [6:0] cin = tv_cin(L);
  wire [6:0] cout = tv_cout(L);

  function [1:0] inc3(input [1:0] v);
    inc3 = (v == 2'd2) ? 2'd0 : v + 2'd1;
  endfunction

  // the slot of kernel tap `tap`: the ring starts at the oldest column
  wire [2:0] slot_sum = {1'b0, wp[L]} + {1'b0, tap};
  wire [1:0] slot = !k3 ? 2'd0 : (slot_sum >= 3'd3) ? slot_sum[1:0] - 2'd3 : slot_sum[1:0];
  wire [9:0] rd_addr = tv_ibase(L) + slot * ({3'd0, cin} + 10'd1) + {3'd0, ch};
  wire [9:0] wr_addr = tv_ibase(Ln) + wp[Ln] * ({3'd0, cout} + 10'd1) + {3'd0, pend_o};
  assign feat_base = tv_ibase(3'd0) + {4'd0, wp[0], 4'd0};
  wire wr_now = pend && ((st == S_BIAS0 && f_valid) || st == S_FIN);

  always @* begin
    r_we = 1'b0;
    r_wdata = pend_val;
    r_addr = rd_addr;
    if (wr_now) begin
      r_addr = wr_addr; r_we = 1'b1;
    end
  end

  assign r_req = f_pre | wr_now;

  wire signed [16:0] prod = $signed(w_r) * $signed({1'b0, a_r});
  wire signed [23:0] shifted = acc >>> 6;
  wire [7:0] relu = acc[23] ? 8'd0 : (|shifted[22:8]) ? 8'd255 : shifted[7:0];
  wire signed [23:0] s_new = score[0] - (score[0] >>> 2) + acc;
  wire signed [24:0] margin = {kw[23], kw} - {bg[23], bg};

  integer i;
  always @(posedge clk) begin
    f_start <= 1'b0;
    f_stop <= 1'b0;
    heard <= 1'b0;
    mac <= 1'b0;
    if (mac) acc <= acc + {{7{prod[16]}}, prod};
    if (!rst_n) begin
      st <= S_IDLE; L <= 3'd0; par <= 8'd0; pend <= 1'b0; leds <= 5'd0; armed <= 1'b1; lastk <= 4'd0;
      for (i = 0; i < 8; i = i + 1) wp[i] <= 2'd0;
      for (i = 0; i < 9; i = i + 1) score[i] <= 24'sd0;
    end else begin
      case (st)
        S_IDLE: if (frame_tick) begin
          wp[0] <= inc3(wp[0]);
          L <= 3'd0;
          st <= S_CHECK;
        end
        S_CHECK: begin
          if (tv_s2(L)) begin
            par[L] <= ~par[L];
            st <= par[L] ? S_START : S_IDLE;      // every second input column
          end else st <= S_START;
        end
        S_START: begin
          f_start <= 1'b1;
          f_addr <= tv_fbase(L);
          o <= 7'd0; tap <= 2'd0; ch <= 7'd0; pend <= 1'b0;
          st <= S_BIAS0;
        end
        S_BIAS0: if (f_valid) begin
          blo <= f_data;
          pend <= 1'b0;                           // the output before this one is written now
          st <= S_BIAS1;
        end
        S_BIAS1: if (f_valid) begin
          acc <= {{8{f_data[7]}}, f_data, blo};
          st <= S_W;
        end
        S_W: if (f_valid) begin
          w_r <= f_data; a_r <= r_rdata; mac <= 1'b1;
          if (ch == cin) begin
            ch <= 7'd0;
            if (tap == (k3 ? 2'd2 : 2'd0)) begin tap <= 2'd0; st <= S_WAIT; end
            else tap <= tap + 2'd1;
          end else ch <= ch + 7'd1;
        end
        S_WAIT: st <= S_OUT;             // the last product is added in this clock
        S_OUT: begin
          if (last_layer) begin
            for (i = 0; i < 8; i = i + 1) score[i] <= score[i+1];
            score[8] <= s_new;
            if (o == 7'd0) bg <= s_new;
            else if (o == 7'd1) begin if (s_new > bg) bg <= s_new; end
            else if (o == 7'd2 || s_new > kw) begin kw <= s_new; kwi <= o[3:0]; end
          end else begin
            pend <= 1'b1; pend_val <= relu; pend_o <= o;
          end
          if (o == cout) begin f_stop <= 1'b1; st <= S_FIN; end
          else begin o <= o + 7'd1; st <= S_BIAS0; end
        end
        S_FIN: begin
          pend <= 1'b0;
          st <= last_layer ? S_DECIDE : S_ADV;
        end
        S_ADV: begin
          wp[Ln] <= tv_k3(Ln) ? inc3(wp[Ln]) : 2'd0;
          L <= Ln;
          st <= S_CHECK;
        end
        S_DECIDE: begin
          if (margin > $signed({1'b0, TV_THRESHOLD})) begin
            // once per utterance: again only after the scores have fallen
            // back, or when a different word takes over
            if (armed || kwi != lastk) begin
              heard <= 1'b1;
              lastk <= kwi;
              if (kwi <= 4'd6) leds <= leds | (5'd1 << (kwi - 4'd2));   // a colour: that one on
              else if (kwi == 4'd7) leds <= 5'b11111;                    // "on"
              else leds <= 5'b00000;                                     // "off"
            end
            armed <= 1'b0;
          end else if (margin <= 25'sd0) armed <= 1'b1;
          st <= S_IDLE;
        end
        default: st <= S_IDLE;
      endcase
    end
  end
endmodule
`default_nettype wire
