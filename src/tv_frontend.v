// SPDX-License-Identifier: Apache-2.0
//
// tv_frontend: an I2S microphone in, 16 band levels out every 20 ms.
//
// This is the hardware form of tv/frontend.py.  Three things happen here:
//
//   1. The microphone.  The clock is 16.384 MHz: 1024 clocks per 16 kHz
//      sample, counted by `ph`.  SCK is clk/16 and WS is clk/1024, so a
//      sample period is 64 SCK periods, as an I2S microphone wants.  The
//      microphone sends its left-channel word, 24 bits, MSB first from the
//      second SCK period.
//
//      No real microphone has been on this interface, so three things about
//      it can be set from the flash header (`mic`; all zero is the above):
//      which SCK period the word starts in (up to four earlier or three
//      later), at which of the 16 clocks of an SCK period a bit is taken
//      (clock 7, the last before SCK rises, unless set otherwise), and
//      whether the word is in the left or the right half of the WS period.
//
//   2. The gain.  `gain` chooses which 16 of those bits are the sample: the
//      top 16 (x1), or the 16 that start 2, 4 or 6 bits lower (x4, x16, x64),
//      limited to the 16-bit range when the bits above them are not just the
//      sign.  A MEMS microphone's word is small for speech at arm's length
//      (-26 dBFS at 94 dB SPL for the MSM261S4030H0), and the network wants
//      word peaks above about -36 dBFS.
//
//      Or the gain sets itself (`agc`, from the flash header): x1 to x64 in
//      steps of two, changed only between blocks of 32 samples (2 ms).  A
//      block with a sample at or above 3/4 of full scale takes the gain one
//      step down at once; 2 seconds (or what the header says) of blocks
//      with no sample at or above 1/8 of full scale take it one step up.
//      So loud speech is turned down within milliseconds and the gain
//      creeps back up in the quiet, slowly enough not to move much between
//      one word and the next.
//
//   3. The filters.  For each of the 16 bands, per sample:
//
//          d    = (x[n] - x[n-2]) << 4
//          y[n] = (B0*d + A1*y[n-1] + A2*y[n-2] + 2^13) >> 14
//          acc += |y[n]| >> 4
//
//      and every 320 samples acc becomes a level, log2 in 1/8 octave steps,
//      and is cleared.
//
// The state of the 16 filters lives in the shared RAM, 9 bytes a band: two
// filter values (3 bytes each, called A and B) and the level sum (3 bytes).
// Every sample, for each band in turn: read the 9 bytes, compute, and write
// back the new filter value over the OLDER of A and B (`par` says which that
// is) and the sum.  So A and B swap roles every sample and nothing is copied.
// The RAM is used in the clocks the network engine leaves free, so every
// access waits for `m_grant`.
//
// The three products of a filter step are each built in four clocks, one
// 4-bit digit of the coefficient at a time from the top (p = 16 p + a * digit),
// which keeps the multiplier small and its path short.
`default_nettype none

module tv_frontend (
    input  wire       clk,
    input  wire       rst_n,         // synchronous, active low

    // The microphone
    input  wire       sd,            // I2S data
    input  wire [1:0] gain,          // 0: x1, 1: x4, 2: x16, 3: x64
    input  wire [7:0] mic,           // the microphone's timing: [3:0] the clock of the SCK
                                     // period at which a bit is taken, as 7 XOR this;
                                     // [6:4] the word starts this many SCK periods after
                                     // the second (two's complement: -4 .. 3); [7] the word
                                     // is in the right half of the WS period
    input  wire [5:0] agc,           // automatic gain: [0] on (`gain` is then ignored),
                                     // [3:1] the most gain it may use, as a power of two
                                     // (6: x64), [5:4] how long the quiet must last for a
                                     // step up: 0 2 s, 1 1 s, 2 4 s, 3 0.5 s
    output wire       sck,           // clk / 16
    output wire       ws,            // clk / 1024: low for the left channel

    // The RAM, as a client that may have to wait
    output reg        m_req,         // an access is wanted in this clock
    output reg        m_we,
    output reg  [9:0] m_addr,
    output reg  [7:0] m_wdata,
    input  wire       m_grant,       // the access is happening in this clock
    input  wire [7:0] m_rdata,       // valid the clock after a granted read

    // With the engine
    input  wire [9:0] feat_base,     // where this frame's 16 levels go
    output reg        frame_tick     // one clock: all 16 levels of a frame have been written
);

  `include "net_params.vh"

  // ---------------------------------------------------------------------
  // The sample period: 1024 clocks
  // ---------------------------------------------------------------------
  reg  [9:0] ph;

  always @(posedge clk)
    if (!rst_n) ph <= 10'd0;
    else ph <= ph + 10'd1;

  assign sck = ph[3];
  assign ws  = ph[9];

  // The SCK period within the sample period, 0..63
  wire [5:0] slot = ph[9:4];

  // ---------------------------------------------------------------------
  // The microphone's word
  // ---------------------------------------------------------------------

  // The microphone's timing, as it was at the start of the frame (it
  // changes only between frames)
  reg         [3:0]  m_ph;             // 7 XOR the clock at which a bit is taken
  reg         [2:0]  m_off;            // SCK periods after the second that the word starts in
  reg                m_right;          // the word is in the right half

  // The SCK period the word's first bit is in, and how many periods on
  // from there the one in hand is
  wire        [5:0]  first = 6'd1 + {{3{m_off[2]}}, m_off} + {m_right, 5'd0};
  wire        [5:0]  rel   = slot - first;

  // The word's 22 most significant bits, taken (unless set otherwise) just
  // before SCK rises in SCK periods 1 to 22.  (The last two of the 24 are
  // never needed.)
  reg         [21:0] sr;

  always @(posedge clk)
    if (ph[3:0] == (4'd7 ^ m_ph) && rel <= 6'd21) sr <= {sr[20:0], sd};

  // The automatic gain's settings, as they were at the start of the frame
  // (they change only between frames), and its state
  reg                a_on;
  reg         [2:0]  a_max;
  reg         [1:0]  a_rel;
  reg         [2:0]  ag;               // the gain it has chosen, as a power of two: 0 .. 6
  reg         [4:0]  ablk;             // sample of the block of 32
  reg                ahot;             // the block has had a sample at or above 3/4 of full scale
  reg                awarm;            // ... at or above 1/8 of full scale
  reg         [10:0] aquiet;           // blocks in a row without one

  // The gain as a power of two, 0 .. 6: the pins' (x1, x4, x16, x64) or
  // the automatic one.  Drop the low bits that are left ...
  wire        [2:0]  g   = a_on ? ag : {gain, 1'b0};
  wire signed [21:0] srs = sr;
  reg  signed [21:0] xg;

  always @* begin
    case (g)
      3'd0:    xg = srs >>> 6;
      3'd1:    xg = srs >>> 5;
      3'd2:    xg = srs >>> 4;
      3'd3:    xg = srs >>> 3;
      3'd4:    xg = srs >>> 2;
      3'd5:    xg = srs >>> 1;
      default: xg = srs;
    endcase
  end

  // ... and limit what is left to 16 bits
  wire               fits = (xg[21:15] == 7'h00) || (xg[21:15] == 7'h7f);
  wire signed [15:0] xs   = fits ? xg[15:0] : xg[21] ? 16'sh8000 : 16'sh7fff;

  // For the automatic gain: the sample's size (a negative one as its
  // complement), and what the block has had with this sample included
  wire        [14:0] xmag    = xs[15] ? ~xs[14:0] : xs[14:0];
  wire               hot_n   = ahot  | (xmag[14] & xmag[13]);
  wire               warm_n  = awarm | (|xmag[14:12]);

  // Quiet blocks before a step up: 2 s, 1 s, 4 s or 0.5 s
  wire        [10:0] a_need  = (a_rel == 2'd0) ? 11'd1000 : (a_rel == 2'd1) ? 11'd500 :
                               (a_rel == 2'd2) ? 11'd2000 : 11'd250;
  wire        [10:0] quiet_n = aquiet + 11'd1;

  // The sample in hand and the two before it
  reg  signed [15:0] x;
  reg  signed [15:0] x1;
  reg  signed [15:0] x2;

  // ---------------------------------------------------------------------
  // States.  The numbers are fixed: the testbench names some of them.
  // ---------------------------------------------------------------------
  localparam F_IDLE = 4'd0;    // wait for the microphone's word
  localparam F_RD   = 4'd1;    // read the band's 9 bytes
  localparam F_MUL  = 4'd2;    // one digit of a product
  localparam F_ADD  = 4'd3;    // add the product to the sum
  localparam F_LOAD = 4'd4;    // register a product's operands
  localparam F_M4   = 4'd6;    // the new filter value
  localparam F_M5   = 4'd7;    // the new level sum
  localparam F_M6   = 4'd8;    // the level
  localparam F_WR   = 4'd9;    // write back
  localparam F_NEXT = 4'd10;   // the next band, or the end of the pass

  // ---------------------------------------------------------------------
  // Registers of the pass over the 16 bands
  // ---------------------------------------------------------------------
  reg         [3:0]  st;               // state
  reg         [3:0]  band;             // band in hand
  reg         [3:0]  idx;              // byte in hand, of a read or a write
  reg                rd_pend;          // m_rdata holds a byte read in the last clock
  reg         [71:0] sv;               // the band's 9 bytes, as they come in
  reg                par;              // which of A and B is the newer filter value
  reg         [8:0]  samp;             // sample within the frame, 0..319

  reg         [1:0]  pi;               // which product: 0 B0*d, 1 A1*y1, 2 A2*y2
  reg         [1:0]  dg;               // which digit of the coefficient, 3 = top
  reg  signed [21:0] ma;               // the product's operand
  reg         [15:0] mb;               // its coefficient: shifts left one digit per step
  reg  signed [37:0] p;                // the product so far
  reg  signed [37:0] sum;              // B0*d + A1*y1 + A2*y2 + rounding

  reg  signed [21:0] ynew;             // the new filter value
  reg         [23:0] accn;             // the new level sum
  reg         [7:0]  level;            // the band's level, at the end of a frame

  // The last sample of the frame: the levels are written and the sums cleared
  wire               last = (samp == 9'd319);

  // ---------------------------------------------------------------------
  // The band's state, as read from the RAM
  // ---------------------------------------------------------------------
  wire signed [21:0] ya  = sv[21:0];
  wire signed [21:0] yb  = sv[45:24];
  wire        [23:0] acc = sv[71:48];

  // par = 0: A is y[n-1] and B is y[n-2]; par = 1: the other way round
  wire signed [21:0] y1  = par ? yb : ya;
  wire signed [21:0] y2  = par ? ya : yb;

  // ---------------------------------------------------------------------
  // The filter step
  // ---------------------------------------------------------------------

  // d = (x[n] - x[n-2]) << 4: zeros at 0 Hz and at 8 kHz
  wire signed [16:0] dx     = x - x2;
  wire signed [21:0] d      = $signed({dx, 4'b0000});

  // One digit of the product: p = 16 p + ma * digit.  Only the top digit of
  // the coefficient is signed.
  wire signed [4:0]  sdigit = {(dg == 2'd3) & mb[15], mb[15:12]};
  wire signed [26:0] part   = ma * sdigit;
  wire signed [37:0] p_next = (p <<< 4) + part;

  // |y|, for the level sum
  wire        [21:0] absy   = ynew[21] ? (~ynew + 22'd1) : ynew;

  // ---------------------------------------------------------------------
  // The level: log2 of the sum in 1/8 octave steps, less 48, not below 0.
  // 8 * (position of the leading one) + the three bits after it.
  // ---------------------------------------------------------------------
  reg         [4:0]  e;                // position of the leading one
  reg         [23:0] norm;             // the sum with its leading one at the top
  reg         [7:0]  lv;
  integer            k;

  always @* begin
    e = 5'd0;
    for (k = 0; k < 24; k = k + 1) if (accn[k]) e = k[4:0];
    norm = accn << (5'd23 - e);
    lv   = {e, norm[22:20]};
    if (accn == 24'd0 || lv < 8'd48) lv = 8'd0;
    else lv = lv - 8'd48;
  end

  // ---------------------------------------------------------------------
  // RAM accesses
  // ---------------------------------------------------------------------

  // The band's 9 bytes: A at +0, B at +3, the sum at +6
  wire        [9:0]  base   = TV_FE_BASE + {3'd0, band, 3'd0} + {6'd0, band};

  // What is written back: the new filter value over the older of A and B,
  // the new sum (zero at the end of a frame), and then, at the end of a
  // frame only, the level
  wire        [23:0] ynew24 = {{2{ynew[21]}}, ynew};
  wire        [23:0] acc_wr = last ? 24'd0 : accn;
  wire        [3:0]  wr_n   = last ? 4'd7 : 4'd6;

  always @* begin
    m_req   = 1'b0;
    m_we    = 1'b0;
    m_addr  = base + {6'd0, idx};
    m_wdata = 8'd0;

    // Reads: bytes 0..8 in order
    if (st == F_RD && idx < 4'd9) m_req = 1'b1;

    // Writes
    if (st == F_WR && idx < wr_n) begin
      m_req = 1'b1;
      m_we  = 1'b1;
      case (idx)
        4'd0:    begin m_addr = base + (par ? 10'd0 : 10'd3); m_wdata = ynew24[7:0];   end
        4'd1:    begin m_addr = base + (par ? 10'd1 : 10'd4); m_wdata = ynew24[15:8];  end
        4'd2:    begin m_addr = base + (par ? 10'd2 : 10'd5); m_wdata = ynew24[23:16]; end
        4'd3:    begin m_addr = base + 10'd6;                 m_wdata = acc_wr[7:0];   end
        4'd4:    begin m_addr = base + 10'd7;                 m_wdata = acc_wr[15:8];  end
        4'd5:    begin m_addr = base + 10'd8;                 m_wdata = acc_wr[23:16]; end
        default: begin m_addr = feat_base + {6'd0, band};     m_wdata = level;         end
      endcase
    end
  end

  // ---------------------------------------------------------------------
  // The state machine
  // ---------------------------------------------------------------------
  always @(posedge clk) begin

    // One-clock signals
    frame_tick <= 1'b0;
    rd_pend    <= 1'b0;

    if (!rst_n) begin
      x    <= 16'sd0;
      x1   <= 16'sd0;
      x2   <= 16'sd0;
      samp <= 9'd0;
      par  <= 1'b0;
      st   <= F_IDLE;
      a_on <= 1'b0;
      m_ph    <= 4'd0;
      m_off   <= 3'd0;
      m_right <= 1'b0;
    end else begin

      // The microphone's timing is taken between frames
      if (frame_tick) begin
        m_ph    <= mic[3:0];
        m_off   <= mic[6:4];
        m_right <= mic[7];
      end

      // The automatic gain's settings are taken between frames.  While it
      // is off its state rests at the start: x8, nothing counted.
      if (frame_tick) begin
        a_on  <= agc[0];
        a_max <= agc[3:1];
        a_rel <= agc[5:4];
      end
      if (!a_on) begin
        ag     <= 3'd3;
        ablk   <= 5'd0;
        ahot   <= 1'b0;
        awarm  <= 1'b0;
        aquiet <= 11'd0;
      end

      // A byte read in the last clock goes in at the top of sv, so that
      // after nine of them byte 0 is at the bottom
      if (rd_pend) sv <= {m_rdata, sv[71:8]};

      case (st)

        // The word is complete after its 22nd bit: the pass starts two SCK
        // periods later (SCK period 24, unless the word is elsewhere).  The pass may run on
        // into the next sample period, as long as it ends before this
        // point comes round again (the testbench checks that it does).
        F_IDLE: if (rel == 6'd23 && ph[3:0] == 4'd0) begin
          x    <= xs;
          band <= 4'd0;
          idx  <= 4'd0;
          st   <= F_RD;

          // The automatic gain: this sample joins its block; after the
          // block's last sample the gain for the next block is decided
          if (a_on) begin
            ablk <= ablk + 5'd1;
            if (ablk != 5'd31) begin
              ahot  <= hot_n;
              awarm <= warm_n;
            end else begin
              ahot  <= 1'b0;
              awarm <= 1'b0;
              if (hot_n) begin
                if (ag != 3'd0) ag <= ag - 3'd1;
                aquiet <= 11'd0;
              end else if (warm_n) aquiet <= 11'd0;
              else if (quiet_n >= a_need) begin
                if (ag < a_max) ag <= ag + 3'd1;
                aquiet <= 11'd0;
              end else aquiet <= quiet_n;
            end
          end
        end

        // Read the band's 9 bytes, one per granted clock, then start the
        // first product.  The sum starts at the rounding constant.
        F_RD: begin
          if (m_req && m_grant) begin
            idx     <= idx + 4'd1;
            rd_pend <= 1'b1;
          end
          if (idx == 4'd9 && !rd_pend) begin
            pi  <= 2'd0;
            dg  <= 2'd3;
            p   <= 38'sd0;
            sum <= 38'sd8192;
            st  <= F_LOAD;
          end
        end

        // The operands of product pi
        F_LOAD: begin
          ma <= (pi == 2'd0) ? d : (pi == 2'd1) ? y1 : y2;
          mb <= tv_coef(band, pi);
          st <= F_MUL;
        end

        // Four digits, top first
        F_MUL: begin
          p  <= p_next;
          mb <= {mb[11:0], 4'h0};
          dg <= dg - 2'd1;
          if (dg == 2'd0) st <= F_ADD;
        end

        // Add the product; three products make the filter step
        F_ADD: begin
          sum <= sum + p;
          p   <= 38'sd0;
          dg  <= 2'd3;
          pi  <= pi + 2'd1;
          st  <= (pi == 2'd2) ? F_M4 : F_LOAD;
        end

        // y[n] = sum >> 14
        F_M4: begin
          ynew <= sum[35:14];
          st   <= F_M5;
        end

        // acc += |y| >> 4
        F_M5: begin
          accn <= acc + {6'd0, absy[21:4]};
          st   <= F_M6;
        end

        // The level of the new sum (used at the end of a frame)
        F_M6: begin
          level <= lv;
          idx   <= 4'd0;
          st    <= F_WR;
        end

        // Write back, one byte per granted clock
        F_WR: begin
          if (m_req && m_grant) idx <= idx + 4'd1;
          if (idx == wr_n) st <= F_NEXT;
        end

        // The next band; after the last one, the sample is done: the
        // samples move down, A and B swap roles, and at the end of a frame
        // the engine is told
        F_NEXT: begin
          idx <= 4'd0;
          if (band == 4'd15) begin
            st         <= F_IDLE;
            x2         <= x1;
            x1         <= x;
            par        <= ~par;
            samp       <= last ? 9'd0 : samp + 9'd1;
            frame_tick <= last;
          end else begin
            band <= band + 4'd1;
            st   <= F_RD;
          end
        end

        default: st <= F_IDLE;
      endcase
    end
  end

endmodule

`default_nettype wire
