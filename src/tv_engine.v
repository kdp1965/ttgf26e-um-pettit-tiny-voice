// SPDX-License-Identifier: Apache-2.0
//
// tv_engine: the neural network, and the decision it leads to.
//
// This is the hardware form of tv/hw.py's Stream.  Every frame (20 ms), each
// layer that has a new input column computes one output column.  For every
// output of that column the engine takes, from the flash stream, a 16-bit
// bias and then one 8-bit weight per input, and multiplies each weight by an
// input byte read from the RAM:
//
//     acc = bias + sum(weight * input)
//     out = min(255, max(0, acc >> 6))        hidden layers
//     score = acc                             the last (linear) layer
//
// The RAM is shared with the front end.  The engine asks for it (`r_req`)
// only in the clock before a flash byte arrives, to read an input, and when
// it writes an output; the front end has every other clock.
//
// The flash starts with a header (see tv/hw.py): the threshold, the number
// of classes and the configuration, read again every time the last layer
// is about to run (a word may have a threshold of its own, read when it is
// the best one), and one byte per class saying what accepting that class
// does to the LEDs, read when a word is accepted.  After that byte the
// word's label (16 bytes at FF00h + 16 * class: what a display shows for it)
// and its color for the pixels (4 bytes at FE80h + 4 * class) are read and
// passed on.  So the word set, the threshold, what the LEDs do
// and what the display says all come with the weights; nothing here knows
// the words.
//
// Programs.  If the header asks for them (byte 15, bit 7) and the chip is
// not in the game, an accepted word may also start a program: a list of
// commands in the flash, whose address is in a table (4 bytes per class at
// FE40h: address low, address high, 01h if the word has a program).  A
// command is 4 bytes:
//
//     00 xx xx xx         END     the program is over
//     01 nn xx xx         LOOP    go back to the program's start, nn times
//                                 in all (FFh: until another word is heard)
//     02 aa xx xx         LEDS    do aa to the LEDs (as a class's action byte)
//     40+p rr gg bb       SET     pixel p (0..6, or 7 for all of them)
//                                 becomes this color
//     80 dd hh xx         TONE    a tone for dd frames (of 20 ms), its half
//                                 period hh * 128 clocks (hh 0: silence);
//                                 the program goes on while it sounds
//     C0 dd xx xx         DELAY   the next command is dd frames later
//
// Commands are taken at the start of a frame, before the network runs, one
// after the other until a DELAY or the end (and 16 at most per frame, so
// that nothing in the flash can hold the network up).  Any accepted word
// stops the program that is running.
//
// Layer geometry (inputs, outputs, kernel, stride, where each layer's input
// lives in the RAM and its weights in the flash) comes from net_params.vh,
// which tv/hw.py writes from the trained network.
`default_nettype none

module tv_engine (
    input  wire        clk,
    input  wire        rst_n,         // synchronous, active low

    // With the front end
    output wire [9:0]  feat_base,     // RAM address where the next frame's 16 band levels go
    input  wire        frame_tick,    // one clock: a frame's band levels have all been written
    input  wire        game_mode,     // no programs in the game

    // The flash stream (tv_flash)
    output reg         f_start,       // one clock: begin a read at f_addr
    output reg  [23:0] f_addr,
    output reg         f_stop,        // one clock: end the read
    input  wire        f_pre,         // f_valid will be high in the next clock
    input  wire        f_valid,       // f_data is a new byte
    input  wire [7:0]  f_data,

    // The RAM (synchronous read: r_rdata follows a read by one clock and then holds)
    output wire        r_req,         // the engine uses the RAM in this clock
    output reg  [9:0]  r_addr,
    output reg         r_we,
    output reg  [7:0]  r_wdata,
    input  wire [7:0]  r_rdata,

    // The result
    output reg  [4:0]  leds,          // the five LEDs
    output reg  [3:0]  lastk,         // the class of the last word accepted (0: none yet)
    output reg         heard,         // one clock: a word has just been accepted

    // For the game: what the flash header says the accepted class does
    output reg         act_valid,     // one clock: act_op and act_mask are the word's
    output reg  [1:0]  act_op,        // 0 turn on, 1 turn off, 2 show exactly, 3 toggle
    output reg  [4:0]  act_mask,      // which LEDs

    // From the flash header's configuration byte (0 until it has been read)
    output reg  [3:0]  cfg,           // [0] display on uio[7:6], [1] pixels on uo_out[2],
                                      // [2] debug stream on uo_out[3], [3] the game sounds
                                      // a color's tone when the player says it
    output reg  [7:0]  lvl_r,         // how bright the pixels' red, green and blue are
    output reg  [7:0]  lvl_g,         // (header bytes 5, 6, 7)
    output reg  [7:0]  lvl_b,
    output wire [5:0]  agc,           // the front end's automatic gain (header byte 13)
    output wire [7:0]  mic,           // the microphone's timing (header byte 3's high half,
                                      // and bits 6..3 of byte 15): see tv_frontend.v
    output reg         seven,         // seven pixels, not five (header byte 15, bit 0)
    output reg         beep,          // a tone for every accepted word (header byte 15, bit 1)
    output reg         cview,         // uo_out[6:2] shows the class of the last word, not the
                                      // LEDs (header byte 15, bit 2)
    output reg         paint,         // one clock: the accepted word has a color for the pixels ...
    output reg  [23:0] paint_rgb,     // ... which is this: {red, green, blue}
    output reg         prog,          // programs are in use (header byte 15, bit 7)
    output reg         pset,          // one clock: a program gives pixel pset_n (7: all) ...
    output wire [2:0]  pset_n,        // ... the color paint_rgb
    output reg         ptone,         // one clock: a program starts a tone: paint_rgb[23:16]
                                      // frames long, half period paint_rgb[15:8] * 128 clocks
    output wire        pix_tick,      // one clock: the frame's commands are done; the pixels
                                      // may be sent (the frame tick itself if none ran)
    output reg         ramtest,       // one clock: the header asks for the RAM test mode
                                      // (byte 14 is 5Ah)
    output reg  [29:0] pal,           // the color of each of the five pixels, six bits each:
                                      // [1:0] red, [3:2] green, [5:4] blue, as 0 off,
                                      // 1 a quarter, 2 half, 3 all of that color's level
                                      // (header bytes 8 to 12)

    // The accepted word's label, for the display: 16 bytes, one at a time
    output reg         lbl_start,     // one clock: a label follows
    output reg         lbl_valid,     // one clock: lbl_data is its next byte
    output reg  [7:0]  lbl_data,

    // For the debug stream
    output reg         decided,       // one clock: a decision is complete; leds and lastk are final
    output reg  [3:0]  ncls_m1,       // the number of classes, minus one (from the flash header)
    input  wire [3:0]  dbg_sel,       // which class's running score ...
    output wire [23:0] dbg_score,     // ... is this (valid between decisions)

    // For the game's random numbers: a bit that depends on the sound
    output wire        noise
);

  `include "net_params.vh"

  // ---------------------------------------------------------------------
  // States.  The numbers are fixed: the testbench names some of them.
  // ---------------------------------------------------------------------
  localparam S_IDLE   = 5'd0;    // wait for the next frame
  localparam S_CHECK  = 5'd1;    // does layer L run for this column?
  localparam S_START  = 5'd2;    // start the flash read at layer L's weights
  localparam S_BIAS0  = 5'd3;    // low byte of an output's bias
  localparam S_BIAS1  = 5'd4;    // high byte of the bias: acc starts from it
  localparam S_W      = 5'd5;    // one weight per flash byte
  localparam S_OUT    = 5'd6;    // the output is complete
  localparam S_FIN    = 5'd7;    // the layer is complete
  localparam S_ADV    = 5'd8;    // go on to the next layer
  localparam S_DECIDE = 5'd9;    // compare the scores with the threshold
  localparam S_WAIT   = 5'd10;   // the last product of an output is being added
  localparam S_HDR    = 5'd11;   // start the flash read at the header
  localparam S_HDRB   = 5'd12;   // the header's four bytes
  localparam S_ACT    = 5'd13;   // start the flash read at a class's LED action
  localparam S_ACTB   = 5'd14;   // the LED action byte
  localparam S_CMP    = 5'd15;   // compare the score just updated
  localparam S_LBL    = 5'd16;   // start the flash read at the accepted class's label
  localparam S_LBLB   = 5'd17;   // the label's 16 bytes
  localparam S_THR    = 5'd18;   // start the flash read at the best word's own threshold
  localparam S_THRB   = 5'd19;   // its three bytes
  localparam S_COL    = 5'd20;   // start the flash read at the accepted class's color
  localparam S_COLB   = 5'd21;   // its four bytes
  localparam S_PT     = 5'd22;   // start the flash read at the accepted class's program entry
  localparam S_PTB    = 5'd23;   // its three bytes
  localparam S_PRG    = 5'd24;   // start the flash read at the program's next command
  localparam S_PRGB   = 5'd25;   // its four bytes
  localparam S_PRGX   = 5'd26;   // do it

  // The commands (the first byte's top two bits; with 0, its low two bits)
  localparam C_SYS    = 2'd0;
  localparam C_SET    = 2'd1;
  localparam C_TONE   = 2'd2;
  localparam C_DELAY  = 2'd3;
  localparam Y_END    = 2'd0;
  localparam Y_LOOP   = 2'd1;
  localparam Y_LEDS   = 2'd2;

  // ---------------------------------------------------------------------
  // Registers
  // ---------------------------------------------------------------------

  // Where the engine is
  reg        [4:0]  st;               // state
  reg        [2:0]  L;                // layer in hand
  reg        [6:0]  o;                // output (channel) in hand
  reg        [6:0]  ch;               // input channel in hand
  reg        [1:0]  tap;              // kernel tap in hand, 0 = oldest column

  // Each layer keeps the last three columns of its input in the RAM as a
  // ring of three slots.  wp[l] is the slot that layer l's next input column
  // is written to, which is also the oldest one once it has been advanced.
  reg        [1:0]  wp [0:7];

  // A layer with stride 2 runs for every second input column: par[l] says
  // which.
  reg        [7:0]  par;

  // The sum in hand
  reg signed [23:0] acc;              // bias + the products so far
  reg        [7:0]  blo;              // the bias's low byte, until the high byte arrives
  reg        [7:0]  w_r;              // a weight ...
  reg        [7:0]  a_r;              // ... and its input, one clock before they are added
  reg               mac;              // w_r and a_r hold a pair to add in this clock

  // An output waiting to be written to the RAM.  It is written while the
  // next output's bias is arriving, when the RAM is not needed for reading.
  reg               pend;
  reg        [7:0]  pend_val;
  reg        [6:0]  pend_o;

  // From the flash header
  reg        [23:0] thr;              // the threshold
  reg        [15:0] tw;               // a word's own threshold, until its last byte arrives
  reg               cfg_ok;           // the header's configuration byte had Ah in its high half
  reg        [5:0]  agc_r;            // header byte 13
  reg               fast;             // header byte 13, bit 6: decide twice as often
  reg        [7:0]  mic_r;            // the microphone's timing, as read
  reg        [3:0]  hb;               // which header byte is next
  reg        [3:0]  lc;               // which label byte is next

  // The program
  reg               prun;             // one is running
  reg        [15:0] pc;               // where its next command is
  reg        [15:0] pstart;           // where its first one is
  reg        [7:0]  pwait;            // frames until the next command
  reg        [7:0]  ploop;            // times it has gone back to the start
  reg        [3:0]  pcap;             // commands done in this frame
  reg        [7:0]  pop;              // the command's first byte
  reg               pdone;            // one clock: this frame's commands are done

  // The scores are a ring of 16 that turns once per class, so that the one
  // in hand is always score[0]; after the last class it turns on (`rot`
  // more times) until it is back where it started.
  reg signed [23:0] score [0:15];
  reg        [3:0]  rot;
  reg signed [23:0] s_reg;            // the score just updated, for the comparisons a clock later

  // The decision
  reg signed [23:0] bg;               // the larger of the silence and unknown scores
  reg signed [23:0] kw;               // the largest word score ...
  reg        [3:0]  kwi;              // ... and its class
  reg               armed;            // the next word over the threshold will be accepted

  // ---------------------------------------------------------------------
  // The layer in hand
  // ---------------------------------------------------------------------
  wire [2:0] Ln         = L + 3'd1;                                // the next layer
  wire       last_layer = (L == TV_NL - 1);
  wire       k3         = tv_k3(L);                                // kernel of 3 (else 1)
  wire [6:0] cin        = tv_cin(L);                               // inputs - 1
  wire [6:0] cout       = last_layer ? {3'd0, ncls_m1} : tv_cout(L);   // outputs - 1

  // The next slot of a ring of three
  function [1:0] inc3(input [1:0] v);
    inc3 = (v == 2'd2) ? 2'd0 : v + 2'd1;
  endfunction

  // ---------------------------------------------------------------------
  // RAM addresses
  // ---------------------------------------------------------------------

  // The slot of kernel tap `tap`: the ring is read from its oldest column
  wire [2:0] slot_sum = {1'b0, wp[L]} + {1'b0, tap};
  wire [1:0] slot     = !k3 ? 2'd0 : (slot_sum >= 3'd3) ? slot_sum[1:0] - 2'd3 : slot_sum[1:0];

  // Read: input `ch` of that slot.  Write: output `pend_o` into the slot the
  // next layer's ring is being written to.
  wire [9:0] rd_addr = tv_ibase(L)  + slot   * ({3'd0, cin}  + 10'd1) + {3'd0, ch};
  wire [9:0] wr_addr = tv_ibase(Ln) + wp[Ln] * ({3'd0, cout} + 10'd1) + {3'd0, pend_o};

  // The front end writes its band levels into layer 0's ring
  assign feat_base = tv_ibase(3'd0) + {4'd0, wp[0], 4'd0};

  // The pending output is written when the next bias byte arrives, or at the
  // end of the layer for the last output
  wire wr_now = pend && ((st == S_BIAS0 && f_valid) || st == S_FIN);

  always @* begin
    r_we    = 1'b0;
    r_wdata = pend_val;
    r_addr  = rd_addr;
    if (wr_now) begin
      r_addr = wr_addr;
      r_we   = 1'b1;
    end
  end

  // A read in the clock before each flash byte, so that the input is there
  // with the weight; and the writes
  assign r_req = f_pre | wr_now;

  // ---------------------------------------------------------------------
  // Arithmetic
  // ---------------------------------------------------------------------

  // weight (signed) * input (unsigned)
  wire signed [16:0] prod    = $signed(w_r) * $signed({1'b0, a_r});

  // A hidden layer's output: acc >> 6, limited to 0..255
  wire signed [23:0] shifted = acc >>> 6;
  wire        [7:0]  relu    = acc[23] ? 8'd0 : (|shifted[22:8]) ? 8'd255 : shifted[7:0];

  // The running score of the class in hand: s = s - s/4 + new
  wire signed [23:0] s_new   = score[0] - (score[0] >>> 2) + acc;

  // The best word against the best of silence and unknown
  wire signed [24:0] margin  = {kw[23], kw} - {bg[23], bg};
  wire               accept  = margin > $signed({1'b0, thr});

  // The automatic gain counts only in an image that has a configuration
  assign agc = cfg_ok ? agc_r : 6'd0;
  assign mic = cfg_ok ? mic_r : 8'd0;

  // Between decisions the ring is at rest: class c's score is score[c]
  assign dbg_score = score[dbg_sel];

  // The low bit of the sum in hand: it follows the weights and the sound
  assign noise     = acc[0];

  // A program's commands are taken when a frame starts, unless it is waiting
  wire       pfetch    = prun && pwait[7:1] == 7'd0;

  // The pixels are sent when the frame's commands have been done, so that
  // no pixel changes color while it is being sent
  assign pix_tick  = (st == S_IDLE && frame_tick && !pfetch) | pdone;
  assign pset_n    = pop[2:0];

  // The command's second byte
  wire [7:0] parg      = paint_rgb[23:16];

  // ---------------------------------------------------------------------
  // The state machine
  // ---------------------------------------------------------------------
  integer i;

  always @(posedge clk) begin

    // One-clock signals
    f_start   <= 1'b0;
    f_stop    <= 1'b0;
    heard     <= 1'b0;
    mac       <= 1'b0;
    act_valid <= 1'b0;
    decided   <= 1'b0;
    lbl_start <= 1'b0;
    lbl_valid <= 1'b0;
    ramtest   <= 1'b0;
    paint     <= 1'b0;
    pset      <= 1'b0;
    ptone     <= 1'b0;
    pdone     <= 1'b0;

    // The pair registered in the last clock is added now
    if (mac) acc <= acc + {{7{prod[16]}}, prod};

    if (!rst_n) begin
      st    <= S_IDLE;
      L     <= 3'd0;
      acc   <= 24'sd0;                // only so that `noise` is defined from the start
      par   <= 8'd0;
      pend  <= 1'b0;
      leds  <= 5'd0;
      armed <= 1'b1;
      lastk <= 4'd0;
      cfg   <= 4'd0;
      cfg_ok <= 1'b0;
      agc_r  <= 6'd0;
      fast   <= 1'b0;
      seven  <= 1'b0;
      beep   <= 1'b0;
      cview  <= 1'b0;
      prog   <= 1'b0;
      prun   <= 1'b0;
      mic_r  <= 8'd0;
      for (i = 0; i < 8; i = i + 1) wp[i] <= 2'd0;
      for (i = 0; i < 16; i = i + 1) score[i] <= 24'sd0;
    end else begin
      case (st)

        // A new frame: its band levels are in layer 0's ring
        // A program that is running has its next commands first, or waits
        // one frame less.
        S_IDLE: if (frame_tick) begin
          wp[0] <= inc3(wp[0]);
          L     <= 3'd0;
          st    <= S_CHECK;
          if (pfetch) begin
            pwait <= 8'd0;
            pcap  <= 4'd0;
            st    <= S_PRG;
          end else if (prun) pwait <= pwait - 8'd1;
        end

        // A layer with stride 2 runs for every second input column; when it
        // does not run, nothing after it does either.  With `fast` the last
        // convolution layer runs for every one of its input columns, stride
        // 2 or not: the same weights then give scores, and a decision, twice
        // as often.
        S_CHECK: begin
          if (tv_s2(L) && !(fast && L == TV_NL - 2)) begin
            par[L] <= ~par[L];
            st     <= par[L] ? S_START : S_IDLE;
          end else st <= last_layer ? S_HDR : S_START;
        end

        // Before the last layer: the threshold, the number of classes, the
        // configuration, the pixels' levels and colors, the automatic gain
        // the RAM test mode and the number of pixels (header bytes 0 to 15)
        S_HDR: begin
          f_start <= 1'b1;
          f_addr  <= 24'd0;
          hb      <= 4'd0;
          st      <= S_HDRB;
        end

        // The configuration byte counts only with Ah in its high half, so
        // that an erased flash (FFh) and an old image (00h) both leave every
        // pin as it was
        S_HDRB: if (f_valid) begin
          hb <= hb + 4'd1;
          case (hb)
            4'd0:  thr[7:0]   <= f_data;
            4'd1:  thr[15:8]  <= f_data;
            4'd2:  thr[23:16] <= f_data;
            4'd3:  begin
              ncls_m1    <= f_data[3:0];
              mic_r[3:0] <= f_data[7:4];
            end
            4'd4:  begin
              cfg    <= (f_data[7:4] == 4'hA) ? f_data[3:0] : 4'd0;
              cfg_ok <= (f_data[7:4] == 4'hA);
            end
            4'd5:  lvl_r      <= f_data;
            4'd6:  lvl_g      <= f_data;
            4'd7:  lvl_b      <= f_data;
            4'd8:  pal[5:0]   <= f_data[5:0];
            4'd9:  pal[11:6]  <= f_data[5:0];
            4'd10: pal[17:12] <= f_data[5:0];
            4'd11: pal[23:18] <= f_data[5:0];
            4'd12: pal[29:24] <= f_data[5:0];
            4'd13: begin
              agc_r <= f_data[5:0];
              fast  <= f_data[6] & cfg_ok;
            end
            4'd14: ramtest <= (f_data == 8'h5A) & cfg_ok;
            default: begin
              seven  <= f_data[0] & cfg_ok;
              beep   <= f_data[1] & cfg_ok;
              cview  <= f_data[2] & cfg_ok;
              prog   <= f_data[7] & cfg_ok;
              mic_r[7:4] <= {f_data[6], f_data[5:3]};
              f_stop <= 1'b1;
              st     <= S_START;
            end
          endcase
        end

        // The layer's weights are one continuous read
        S_START: begin
          f_start <= 1'b1;
          f_addr  <= tv_fbase(L);
          o       <= 7'd0;
          tap     <= 2'd0;
          ch      <= 7'd0;
          pend    <= 1'b0;
          st      <= S_BIAS0;
        end

        // The bias, low byte first.  The output before this one is written
        // to the RAM in this clock (wr_now).
        S_BIAS0: if (f_valid) begin
          blo  <= f_data;
          pend <= 1'b0;
          st   <= S_BIAS1;
        end

        S_BIAS1: if (f_valid) begin
          acc <= {{8{f_data[7]}}, f_data, blo};
          st  <= S_W;
        end

        // One weight per byte, in the order tap (oldest first), then input
        // channel.  The input was read from the RAM in the clock before.
        S_W: if (f_valid) begin
          w_r <= f_data;
          a_r <= r_rdata;
          mac <= 1'b1;
          if (ch == cin) begin
            ch <= 7'd0;
            if (tap == (k3 ? 2'd2 : 2'd0)) begin
              tap <= 2'd0;
              st  <= S_WAIT;
            end else tap <= tap + 2'd1;
          end else ch <= ch + 7'd1;
        end

        // The last product is added in this clock
        S_WAIT: st <= S_OUT;

        // acc is complete.  A hidden layer's output waits to be written; the
        // last layer's updates the class's running score.
        S_OUT: begin
          if (last_layer) begin
            for (i = 0; i < 15; i = i + 1) score[i] <= score[i+1];
            score[15] <= s_new;
            s_reg     <= s_new;
            if (o == cout) f_stop <= 1'b1;
            st <= S_CMP;
          end else begin
            pend     <= 1'b1;
            pend_val <= relu;
            pend_o   <= o;
            if (o == cout) begin
              f_stop <= 1'b1;
              st     <= S_FIN;
            end else begin
              o  <= o + 7'd1;
              st <= S_BIAS0;
            end
          end
        end

        // Classes 0 and 1 are silence and unknown: keep the larger.  From
        // class 2 on, keep the largest word and which it is (the first of
        // equal ones).
        S_CMP: begin
          if (o == 7'd0) bg <= s_reg;
          else if (o == 7'd1) begin
            if (s_reg > bg) bg <= s_reg;
          end else if (o == 7'd2 || s_reg > kw) begin
            kw  <= s_reg;
            kwi <= o[3:0];
          end
          rot <= 4'd15 - ncls_m1;
          if (o == cout) st <= S_FIN;
          else begin
            o  <= o + 7'd1;
            st <= S_BIAS0;
          end
        end

        // The layer is complete (its last output is written in this clock).
        // After the last layer, turn the score ring past the classes that
        // are not in use, back to where it started.
        S_FIN: begin
          pend <= 1'b0;
          if (!last_layer) st <= S_ADV;
          else if (rot == 4'd0) st <= S_THR;
          else begin
            for (i = 0; i < 15; i = i + 1) score[i] <= score[i+1];
            score[15] <= score[0];
            rot       <= rot - 4'd1;
          end
        end

        // The next layer has a new input column
        S_ADV: begin
          wp[Ln] <= tv_k3(Ln) ? inc3(wp[Ln]) : 2'd0;
          L      <= Ln;
          st     <= S_CHECK;
        end

        // The best word may have a threshold of its own: 3 bytes, low first,
        // at FEC0h + 4 * class.  With FFh as the third (an erased flash) it
        // has none, and the header's threshold stands.
        S_THR: begin
          f_start <= 1'b1;
          f_addr  <= {8'h00, 8'hFE, 2'b11, kwi, 2'b00};
          hb      <= 4'd0;
          st      <= S_THRB;
        end

        S_THRB: if (f_valid) begin
          hb <= hb + 4'd1;
          case (hb)
            4'd0: tw[7:0]  <= f_data;
            4'd1: tw[15:8] <= f_data;
            default: begin
              if (f_data != 8'hFF) thr <= {f_data, tw};
              f_stop <= 1'b1;
              st     <= S_DECIDE;
            end
          endcase
        end

        // A word is accepted once per utterance: again only after the scores
        // have fallen back (margin <= 0), or when a different word takes over
        S_DECIDE: begin
          st      <= S_IDLE;
          decided <= 1'b1;
          if (accept) begin
            if (armed || kwi != lastk) begin
              heard   <= 1'b1;
              lastk   <= kwi;
              prun    <= 1'b0;                  // a program that is running stops
              ploop   <= 8'd0;
              st      <= S_ACT;
              decided <= 1'b0;                  // not yet: the LEDs change first
            end
            armed <= 1'b0;
          end else if (margin <= 25'sd0) armed <= 1'b1;
        end

        // What the accepted class does to the LEDs: header byte 16 + class
        S_ACT: begin
          f_start <= 1'b1;
          f_addr  <= {20'h00001, lastk};
          st      <= S_ACTB;
        end

        // Bits 6..5: 0 turn the masked LEDs on, 1 turn them off, 2 show
        // exactly the mask, 3 toggle them
        S_ACTB: if (f_valid) begin
          case (f_data[6:5])
            2'd0:    leds <= leds |  f_data[4:0];
            2'd1:    leds <= leds & ~f_data[4:0];
            2'd2:    leds <= f_data[4:0];
            default: leds <= leds ^  f_data[4:0];
          endcase
          act_valid <= 1'b1;
          act_op    <= f_data[6:5];
          act_mask  <= f_data[4:0];
          f_stop    <= 1'b1;
          st        <= S_LBL;
        end

        // The word's label: 16 bytes at FF00h + 16 * class
        S_LBL: begin
          f_start   <= 1'b1;
          f_addr    <= {8'h00, 8'hFF, lastk, 4'h0};
          lbl_start <= 1'b1;
          lc        <= 4'd0;
          st        <= S_LBLB;
        end

        S_LBLB: if (f_valid) begin
          lbl_valid <= 1'b1;
          lbl_data  <= f_data;
          lc        <= lc + 4'd1;
          if (lc == 4'd15) begin
            f_stop <= 1'b1;
            st     <= S_COL;
          end
        end

        // The word's color for the pixels: red, green, blue and a fourth
        // byte, at FE80h + 4 * class.  The fourth is 01h if the word has a
        // color; anything else (an erased flash) and it has none.
        S_COL: begin
          f_start <= 1'b1;
          f_addr  <= {8'h00, 8'hFE, 2'b10, lastk, 2'b00};
          lc      <= 4'd0;
          st      <= S_COLB;
        end

        S_COLB: if (f_valid) begin
          lc <= lc + 4'd1;
          case (lc[1:0])
            2'd0: paint_rgb[23:16] <= f_data;
            2'd1: paint_rgb[15:8]  <= f_data;
            2'd2: paint_rgb[7:0]   <= f_data;
            default: begin
              paint   <= (f_data == 8'h01);
              f_stop  <= 1'b1;
              if (prog && !game_mode) st <= S_PT;
              else begin
                decided <= 1'b1;
                st      <= S_IDLE;
              end
            end
          endcase
        end

        // The word's program: its address, low byte first, and a third byte,
        // at FE40h + 4 * class.  The third is 01h if the word has a program;
        // anything else (an erased flash) and it has none.  The program's
        // first commands are taken when the next frame starts.
        S_PT: begin
          f_start <= 1'b1;
          f_addr  <= {8'h00, 8'hFE, 2'b01, lastk, 2'b00};
          lc      <= 4'd0;
          st      <= S_PTB;
        end

        S_PTB: if (f_valid) begin
          lc <= lc + 4'd1;
          case (lc[1:0])
            2'd0: pc[7:0]  <= f_data;
            2'd1: pc[15:8] <= f_data;
            default: begin
              prun    <= (f_data == 8'h01);
              pstart  <= pc;
              pwait   <= 8'd0;
              decided <= 1'b1;
              f_stop  <= 1'b1;
              st      <= S_IDLE;
            end
          endcase
        end

        // A command: four bytes at pc.  The last three go where a word's
        // color goes, which is what SET wants them for.
        S_PRG: begin
          f_start <= 1'b1;
          f_addr  <= {8'h00, pc};
          lc      <= 4'd0;
          st      <= S_PRGB;
        end

        S_PRGB: if (f_valid) begin
          lc <= lc + 4'd1;
          case (lc[1:0])
            2'd0: pop              <= f_data;
            2'd1: paint_rgb[23:16] <= f_data;
            2'd2: paint_rgb[15:8]  <= f_data;
            default: begin
              paint_rgb[7:0] <= f_data;
              pc             <= pc + 16'd4;
              f_stop         <= 1'b1;
              st             <= S_PRGX;
            end
          endcase
        end

        // Do it, and go on to the next command unless this one ends the
        // frame's commands (or was the sixteenth)
        S_PRGX: begin
          pcap <= pcap + 4'd1;
          if (pcap == 4'd15) begin
            pdone <= 1'b1;
            st    <= S_CHECK;
          end else st <= S_PRG;

          case (pop[7:6])
            C_SET:  pset  <= 1'b1;
            C_TONE: ptone <= 1'b1;

            C_DELAY: begin
              pwait <= parg;
              pdone <= 1'b1;
              st    <= S_CHECK;
            end

            default:
              case (pop[1:0])

                // Back to the start, unless that has been done often enough
                Y_LOOP:
                  if (parg == 8'hFF || ploop != parg) begin
                    pc    <= pstart;
                    ploop <= (parg == 8'hFF) ? ploop : ploop + 8'd1;
                  end else begin
                    prun  <= 1'b0;
                    pdone <= 1'b1;
                    st    <= S_CHECK;
                  end

                // The LEDs, as a class's action does it
                Y_LEDS:
                  case (parg[6:5])
                    2'd0:    leds <= leds |  parg[4:0];
                    2'd1:    leds <= leds & ~parg[4:0];
                    2'd2:    leds <= parg[4:0];
                    default: leds <= leds ^  parg[4:0];
                  endcase

                // END, and anything unknown
                default: begin
                  prun  <= 1'b0;
                  pdone <= 1'b1;
                  st    <= S_CHECK;
                end
              endcase
          endcase
        end

        default: st <= S_IDLE;
      endcase
    end
  end

endmodule

`default_nettype wire
