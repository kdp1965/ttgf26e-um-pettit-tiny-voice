// SPDX-License-Identifier: Apache-2.0
//
// tv_debug: what the chip hears and what it makes of it, as a serial stream.
//
// With `en` high this sends, at 115200 baud (8 data bits, no parity, one stop
// bit; the bit is 142 clocks, 115380 baud at 16.384 MHz):
//
//   every frame (20 ms)        F0, then the 16 band levels
//   every decision (160 ms)    F1, the number of classes, each class's running
//                              score (3 bytes, low byte first, two's
//                              complement), the class of the last word
//                              accepted, the five LEDs
//
// There is no escaping: F0 and F1 can also be data.  A receiver finds the
// packets by the pauses between them (a frame packet takes 1.5 ms of the 20).
//
// The band levels are read back from the RAM, where the front end has just
// put them, in clocks that neither the engine nor the front end uses; they
// stay there for three frames.  The scores are the engine's own registers,
// which do not change between decisions.  With `en` low this block never
// touches the RAM and its output idles high.
`default_nettype none

module tv_debug (
    input  wire        clk,
    input  wire        rst_n,         // synchronous, active low
    input  wire        en,            // send the stream

    // What to send
    input  wire        frame_tick,    // a frame's band levels are in the RAM ...
    input  wire [9:0]  feat_base,     // ... here (the address in the clock of frame_tick)
    input  wire        decided,       // one clock: the scores, lastk and leds are final
    input  wire [3:0]  ncls_m1,       // the number of classes, minus one
    output wire [3:0]  dbg_sel,       // which class's score ...
    input  wire [23:0] dbg_score,     // ... is this
    input  wire [3:0]  lastk,
    input  wire [4:0]  leds,

    // The RAM, as the client that waits for both others
    output wire        d_req,
    output wire [9:0]  d_addr,
    input  wire        d_grant,
    input  wire [7:0]  d_rdata,       // valid the clock after a granted read

    output wire        tx
);

  // One bit of the serial stream, in clocks
  localparam [7:0] BIT_CLOCKS = 8'd142;

  // ---------------------------------------------------------------------
  // States
  // ---------------------------------------------------------------------
  localparam D_IDLE  = 3'd0;    // nothing to send
  localparam D_FHDR  = 3'd1;    // the frame packet's F0
  localparam D_FRD   = 3'd2;    // read a band level from the RAM
  localparam D_FGET  = 3'd3;    // the level is on d_rdata: send it
  localparam D_DHDR  = 3'd4;    // the decision packet's F1
  localparam D_DNUM  = 3'd5;    // the number of classes
  localparam D_DSC   = 3'd6;    // the scores, three bytes each
  localparam D_DEND  = 3'd7;    // lastk, then the LEDs

  // ---------------------------------------------------------------------
  // Registers
  // ---------------------------------------------------------------------
  reg  [2:0] st;                      // state
  reg        pf;                      // a frame packet is waiting
  reg        pd;                      // a decision packet is waiting
  reg  [9:0] fbase;                   // where that frame's levels are
  reg  [4:0] i;                       // level, or class, in hand
  reg  [1:0] b;                       // byte of a score, or of the ending, in hand

  // The byte sender: start bit, 8 data bits low first, stop bit
  reg  [9:0] sh;                      // what is left to send; bit 0 is on the pin
  reg  [3:0] nbits;                   // bits left, 0 = idle
  reg  [7:0] bt;                      // clocks left of the bit on the pin
  wire       idle = (nbits == 4'd0);

  assign tx      = idle ? 1'b1 : sh[0];
  assign dbg_sel = i[3:0];
  assign d_req   = (st == D_FRD) && idle;
  assign d_addr  = fbase + {5'd0, i};

  // One byte of the score in hand
  wire [7:0] score_byte = (b == 2'd0) ? dbg_score[7:0] : (b == 2'd1) ? dbg_score[15:8] : dbg_score[23:16];

  // ---------------------------------------------------------------------
  // The byte to send next, and whether one is sent in this clock
  // ---------------------------------------------------------------------
  reg  [7:0] byte_out;
  reg        send;

  always @* begin
    byte_out = 8'h00;
    send     = 1'b0;
    if (idle) begin
      case (st)
        D_FHDR: begin byte_out = 8'hF0;                    send = 1'b1; end
        D_FGET: begin byte_out = d_rdata;                  send = 1'b1; end
        D_DHDR: begin byte_out = 8'hF1;                    send = 1'b1; end
        D_DNUM: begin byte_out = {3'd0, ncls_m1} + 8'd1;   send = 1'b1; end
        D_DSC:  begin byte_out = score_byte;               send = 1'b1; end
        D_DEND: begin byte_out = b[0] ? {3'd0, leds} : {4'd0, lastk}; send = 1'b1; end
        default: ;
      endcase
    end
  end

  always @(posedge clk) begin
    if (!rst_n || !en) begin
      st    <= D_IDLE;
      pf    <= 1'b0;
      pd    <= 1'b0;
      nbits <= 4'd0;
    end else begin

      // What is waiting to be sent.  A frame's levels are found through the
      // address the front end wrote them to.
      if (frame_tick) begin
        pf    <= 1'b1;
        fbase <= feat_base;
      end
      if (decided) pd <= 1'b1;

      // The byte sender
      if (send) begin
        sh    <= {1'b1, byte_out, 1'b0};
        nbits <= 4'd10;
        bt    <= BIT_CLOCKS - 8'd1;
      end else if (!idle) begin
        if (bt == 8'd0) begin
          sh    <= {1'b1, sh[9:1]};
          nbits <= nbits - 4'd1;
          bt    <= BIT_CLOCKS - 8'd1;
        end else bt <= bt - 8'd1;
      end

      // The packets
      case (st)

        // The frame packet first: its levels are overwritten sooner
        D_IDLE: begin
          i <= 5'd0;
          b <= 2'd0;
          if (pf) begin
            pf <= 1'b0;
            st <= D_FHDR;
          end else if (pd) begin
            pd <= 1'b0;
            st <= D_DHDR;
          end
        end

        D_FHDR: if (send) st <= D_FRD;

        // One level: read it when the RAM is free, send it the clock after
        D_FRD: if (d_grant) st <= D_FGET;

        D_FGET: begin
          i  <= i + 5'd1;
          st <= (i == 5'd15) ? D_IDLE : D_FRD;
        end

        D_DHDR: if (send) st <= D_DNUM;

        D_DNUM: if (send) st <= D_DSC;

        // Three bytes per class, low byte first
        D_DSC: if (send) begin
          if (b == 2'd2) begin
            b <= 2'd0;
            if (i[3:0] == ncls_m1) st <= D_DEND;
            else i <= i + 5'd1;
          end else b <= b + 2'd1;
        end

        // The class of the last word accepted, then the LEDs
        D_DEND: if (send) begin
          b <= 2'd1;
          if (b[0]) st <= D_IDLE;
        end

        default: st <= D_IDLE;
      endcase
    end
  end

endmodule

`default_nettype wire
