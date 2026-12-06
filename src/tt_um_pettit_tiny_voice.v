// SPDX-License-Identifier: Apache-2.0
//
// Tiny Voice: an I2S microphone in, a keyword spotter, five LEDs out.
//
//   ui_in[0]     microphone SD
//   ui_in[1]     uo_out[7] enable: the pin is low unless this is high (so that
//                a speaker on it can be kept quiet)
//   ui_in[3:2]   microphone gain: 0 x1, 1 x4, 2 x16, 3 x64 (ignored when the
//                flash turns the automatic gain on)
//   ui_in[4]     game mode: the LEDs and uo_out[7] belong to the memory game
//   ui_in[5]     debug stream: uo_out[7] is a 115200 baud serial output
//   ui_in[7:6]   weight bank: which 64 KB of the flash holds the header and weights
//
//   uo_out[0]    microphone SCK (clk/16)
//   uo_out[1]    microphone WS (clk/1024)
//   uo_out[6:2]  five LEDs (with the color words: bit 2 red, then green, blue,
//                yellow, white); or, if the flash header says so (byte 15,
//                bit 2), [5:2] the class number of the last word accepted
//                and [6] high once there has been one
//   uo_out[7]    changes level every time a word is accepted: the strobe for
//                either view.  In game mode, the game's tone (a square wave for
//                a buzzer); with the debug stream on, the stream.
//
//   uio          QSPI flash with the weights, on the pinout of the Tiny Tapeout
//                QSPI PMOD: [0] CS, [1] D0, [2] D1, [3] SCK, [4] D2, [5] D3;
//                [6] and [7], the PMOD's RAM selects, are held high
//
// Byte 4 of the flash header can move three things, for a board made for
// this design (it counts only as Ah in its high half; anything else, and
// the pins are as above):
//
//   bit 0        uio[6] and uio[7] are I2C SCL and SDA (open drain) to an
//                HT16K33 display with four 14-segment characters: the word
//                just heard, or the game's scores
//   bit 1        uo_out[2] is the data line of five WS2812 pixels that show
//                the five LEDs, each in a color of its own (header bytes
//                5 to 7 say how bright red, green and blue are, 8 to 12 the
//                color of each pixel).  With bit 0 of header byte 15 there
//                are seven pixels: in the game its four colors are on pixels
//                0, 2, 4 and 6; otherwise every color word said paints the
//                next pixel in its color (tv_pixels.v)
//   bit 2        the debug stream is on uo_out[3], so that uo_out[7] keeps
//                the strobe or the tone
//   bit 3        in the game, a color the player says right sounds its tone
//
// After every reset the RAM is tested for 1.4 ms (tv_bist) before anything
// else runs.  If the test finds a fault, the class view (see uo_out[6:2])
// shows class 15 without its "there has been one" bit, 01111 on
// uo_out[6:2], until the first word is accepted; the debug stream's first
// packet has the details.
//
// With 5Ah in byte 14 of the flash header the chip becomes a RAM tester
// 160 ms after reset, until the next reset: nothing else runs, ui_in is a
// byte, uio_in[1], [2] and [4] are strobes that say what to do with it and
// uo_out is the RAM's output (tv_ramtest.v has the details).
//
// With bit 7 of byte 15 of the flash header, and outside the game, a word
// can start a program: a list of commands in the flash that set pixels and
// LEDs, sound tones and wait (tv_engine.v has the details).  uo_out[7] is
// then a tone output, low when nothing sounds.
//
// The clock is 16.384 MHz (1024 clocks per 16 kHz sample).  It must not be
// below 16.0 MHz: the microphone's SCK, clk/16, has to stay at or above 1 MHz.
//
// The blocks:
//
//   tv_frontend   microphone -> 16 band levels per 20 ms, written to the RAM
//   tv_engine     the network: RAM and flash -> scores -> accepted words, LEDs
//   tv_flash      the flash as a stream of bytes
//   tv_ram        1 KB shared by the front end and the engine
//   tv_bist       the test of that RAM, run after every reset
//   tv_ramtest    the RAM on the pins, when the flash asks for that
//   tv_beep       a tone for every accepted word, when the flash asks for that
//   tv_game       the memory game played by voice (ui_in[4])
//   tv_debug      band levels and scores as a serial stream (ui_in[5])
//   tv_display    the word or the scores on an I2C display
//   tv_pixels     the LEDs as WS2812 pixels
`default_nettype none

module tt_um_pettit_tiny_voice (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

  // ---------------------------------------------------------------------
  // Reset through two registers: the reset pin then has a whole clock to
  // reach every register instead of sharing its clock with the pin delay.
  // It is still applied at once (rst_n itself is in the AND), and released
  // two clocks after the pin.
  // ---------------------------------------------------------------------
  reg  [1:0]  rst_sync;

  always @(posedge clk) rst_sync <= {rst_sync[0], rst_n};

  wire        rst_s = rst_sync[1] & rst_n;

  // The RAM test mode, once the flash header has asked for it, until reset
  wire        rt_ask;
  reg         rt;

  always @(posedge clk)
    if (!rst_s) rt <= 1'b0;
    else if (rt_ask) rt <= 1'b1;

  // The RAM's own test runs first; everything else is held in reset until
  // it is over, and again in the RAM test mode
  wire        bist_done;
  wire        rst_c = rst_s & bist_done & ~rt;

  // ---------------------------------------------------------------------
  // Between the blocks
  // ---------------------------------------------------------------------

  // Front end <-> engine
  wire        frame_tick;             // a frame's band levels are in the RAM
  wire [9:0]  feat_base;              // where the next frame's levels go

  // Engine <-> flash
  wire        f_start;
  wire        f_stop;
  wire        f_pre;
  wire        f_valid;
  wire [23:0] f_addr;
  wire [7:0]  f_data;

  // Engine -> RAM
  wire        e_req;
  wire        e_we;
  wire [9:0]  e_addr;
  wire [7:0]  e_wdata;

  // Front end -> RAM
  wire        m_req;
  wire        m_we;
  wire [9:0]  m_addr;
  wire [7:0]  m_wdata;

  // RAM -> both
  wire [7:0]  r_rdata;

  // The result
  wire [4:0]  leds;
  wire [3:0]  lastk;
  wire        heard;

  // Engine -> game
  wire        act_valid;
  wire [1:0]  act_op;
  wire [4:0]  act_mask;
  wire        noise;
  wire [4:0]  game_leds;
  wire        game_tone;
  wire [7:0]  game_score;
  wire [7:0]  game_best;

  // Engine -> display, and the display's and the pixels' lines
  wire [3:0]  cfg;
  wire [7:0]  lvl_r;
  wire [7:0]  lvl_g;
  wire [7:0]  lvl_b;
  wire [29:0] pal;
  wire [5:0]  agc;
  wire [7:0]  mic;
  wire        seven;
  wire        beep;
  wire        beep_tone;
  wire        cview;
  wire        paint;
  wire [23:0] paint_rgb;
  wire        prog;
  wire        pset;
  wire [2:0]  pset_n;
  wire        ptone;
  wire        pix_tick;
  wire        lbl_start;
  wire        lbl_valid;
  wire [7:0]  lbl_data;
  wire        i2c_scl;
  wire        i2c_sda;
  wire        pix_data;

  // What the flash header's configuration byte asks for
  wire        cfg_display = cfg[0];
  wire        cfg_pixels  = cfg[1];
  wire        cfg_dbg_pin = cfg[2];
  wire        cfg_echo    = cfg[3];

  // Engine <-> debug stream, and its RAM reads
  wire        decided;
  wire [3:0]  ncls_m1;
  wire [3:0]  dbg_sel;
  wire [23:0] dbg_score;
  wire        d_req;
  wire [9:0]  d_addr;
  wire        dbg_tx;

  // The RAM test's use of the RAM, and its result
  wire        b_en;
  wire        b_we;
  wire [9:0]  b_addr;
  wire [7:0]  b_wdata;
  wire        bist_fail;
  wire [15:0] bist_errs;
  wire [9:0]  bist_first;
  wire [7:0]  bist_mask;

  // The RAM test mode's use of the RAM
  wire        t_en;
  wire        t_we;
  wire [9:0]  t_addr;
  wire [7:0]  t_wdata;

  // The mode pins
  wire        game_mode  = ui_in[4];
  wire        debug_mode = ui_in[5];
  wire [1:0]  bank       = ui_in[7:6];

  // The pins
  wire        mic_sck;
  wire        mic_ws;
  wire        cs_n;
  wire        sck;
  wire [3:0]  dout;
  wire [3:0]  doe;

  // ---------------------------------------------------------------------
  // The blocks
  // ---------------------------------------------------------------------
  tv_frontend fe (
      .clk       (clk),
      .rst_n     (rst_c),
      .sd        (ui_in[0]),
      .gain      (ui_in[3:2]),
      .mic       (mic),
      .agc       (agc),
      .sck       (mic_sck),
      .ws        (mic_ws),
      .m_req     (m_req),
      .m_we      (m_we),
      .m_addr    (m_addr),
      .m_wdata   (m_wdata),
      .m_grant   (m_req & ~e_req),
      .m_rdata   (r_rdata),
      .feat_base (feat_base),
      .frame_tick(frame_tick)
  );

  tv_engine eng (
      .clk       (clk),
      .rst_n     (rst_c),
      .feat_base (feat_base),
      .frame_tick(frame_tick),
      .game_mode (game_mode),
      .f_start   (f_start),
      .f_addr    (f_addr),
      .f_stop    (f_stop),
      .f_pre     (f_pre),
      .f_valid   (f_valid),
      .f_data    (f_data),
      .r_req     (e_req),
      .r_addr    (e_addr),
      .r_we      (e_we),
      .r_wdata   (e_wdata),
      .r_rdata   (r_rdata),
      .leds      (leds),
      .lastk     (lastk),
      .heard     (heard),
      .act_valid (act_valid),
      .act_op    (act_op),
      .act_mask  (act_mask),
      .cfg       (cfg),
      .lvl_r     (lvl_r),
      .lvl_g     (lvl_g),
      .lvl_b     (lvl_b),
      .pal       (pal),
      .agc       (agc),
      .mic       (mic),
      .seven     (seven),
      .beep      (beep),
      .cview     (cview),
      .paint     (paint),
      .paint_rgb (paint_rgb),
      .prog      (prog),
      .pset      (pset),
      .pset_n    (pset_n),
      .ptone     (ptone),
      .pix_tick  (pix_tick),
      .ramtest   (rt_ask),
      .lbl_start (lbl_start),
      .lbl_valid (lbl_valid),
      .lbl_data  (lbl_data),
      .decided   (decided),
      .ncls_m1   (ncls_m1),
      .dbg_sel   (dbg_sel),
      .dbg_score (dbg_score),
      .noise     (noise)
  );

  tv_flash fl (
      .clk  (clk),
      .rst_n(rst_c),
      .start(f_start),
      .addr ({6'd0, bank, f_addr[15:0]}),     // the header and weights fit in 64 KB
      .stop (f_stop),
      .pre  (f_pre),
      .valid(f_valid),
      .data (f_data),
      .cs_n (cs_n),
      .sck  (sck),
      .dout (dout),
      .doe  (doe),
      .din  ({uio_in[5], uio_in[4], uio_in[2], uio_in[1]})
  );

`ifdef TV_NO_BIST

  // (The FPGA build, which is short of room and whose RAM is not the chip's,
  // leaves the RAM's self-test out: it is over at once and found nothing.)
  assign bist_done  = 1'b1;
  assign b_en       = 1'b0;
  assign b_we       = 1'b0;
  assign b_addr     = 10'd0;
  assign b_wdata    = 8'd0;
  assign bist_fail  = 1'b0;
  assign bist_errs  = 16'd0;
  assign bist_first = 10'd0;
  assign bist_mask  = 8'd0;

`else

  tv_bist bist (
      .clk    (clk),
      .rst_n  (rst_s),
      .done   (bist_done),
      .r_en   (b_en),
      .r_we   (b_we),
      .r_addr (b_addr),
      .r_wdata(b_wdata),
      .r_rdata(r_rdata),
      .fail   (bist_fail),
      .errs   (bist_errs),
      .first  (bist_first),
      .mask   (bist_mask)
  );

`endif

  tv_ramtest ramtest (
      .clk    (clk),
      .en     (rt),
      .ui_in  (ui_in),
      .op_in  ({uio_in[4], uio_in[2], uio_in[1]}),
      .r_en   (t_en),
      .r_we   (t_we),
      .r_addr (t_addr),
      .r_wdata(t_wdata)
  );

  // Until its test is over the RAM is the test's, and in the RAM test mode
  // the pins'.  Otherwise the engine has it whenever it asks; the front
  // end waits for the engine, and the debug stream (which only reads) for
  // both.
  tv_ram ram (
      .clk  (clk),
      .en   (!bist_done ? b_en    : rt ? t_en    : e_req | m_req | d_req),
      .addr (!bist_done ? b_addr  : rt ? t_addr  : e_req ? e_addr  : m_req ? m_addr  : d_addr),
      .we   (!bist_done ? b_we    : rt ? t_we    : e_req ? e_we    : m_req ? m_we    : 1'b0),
      .wdata(!bist_done ? b_wdata : rt ? t_wdata : e_req ? e_wdata : m_wdata),
      .rdata(r_rdata)
  );

`ifdef TV_NO_GAME

  // (An FPGA build that needs the room can leave the game out: the game
  // mode then shows nothing and is silent.)
  assign game_score = 8'd0;
  assign game_best  = 8'd0;
  assign game_leds  = 5'd0;
  assign game_tone  = 1'b0;

`else

  // The microphone's data bit stirs the game's random numbers too
  tv_game game (
      .clk       (clk),
      .rst_n     (rst_c),
      .en        (game_mode),
      .frame_tick(frame_tick),
      .echo      (cfg_echo),
      .act_valid (act_valid),
      .act_op    (act_op),
      .act_mask  (act_mask),
      .noise     (noise ^ ui_in[0]),
      .score     (game_score),
      .best      (game_best),
      .leds      (game_leds),
      .tone      (game_tone)
  );

`endif

  tv_debug dbg (
      .clk       (clk),
      .rst_n     (rst_c),
      .en        (debug_mode),
      .frame_tick(frame_tick),
      .feat_base (feat_base),
      .decided   (decided),
      .ncls_m1   (ncls_m1),
      .dbg_sel   (dbg_sel),
      .dbg_score (dbg_score),
      .lastk     (lastk),
      .leds      (leds),
      .bist_fail (bist_fail),
      .bist_errs (bist_errs),
      .bist_first(bist_first),
      .bist_mask (bist_mask),
      .d_req     (d_req),
      .d_addr    (d_addr),
      .d_grant   (d_req & ~e_req & ~m_req),
      .d_rdata   (r_rdata),
      .tx        (dbg_tx)
  );

  tv_display disp (
      .clk       (clk),
      .rst_n     (rst_c),
      .en        (cfg_display),
      .frame_tick(frame_tick),
      .game_mode (game_mode),
      .lbl_start (lbl_start),
      .lbl_valid (lbl_valid),
      .lbl_data  (lbl_data),
      .score     (game_score),
      .best      (game_best),
      .scl       (i2c_scl),
      .sda       (i2c_sda)
  );

  // The pixels show the LEDs whatever uo_out[6:2] is showing; or, seven of
  // them and not in the game, the colors of the words as they are said.
  // A word that shows no LEDs ("off") wipes those.
  tv_pixels pixels (
      .clk       (clk),
      .rst_n     (rst_c),
      .en        (cfg_pixels),
      .frame_tick(pix_tick),
      .seven     (seven),
      .game_mode (game_mode),
      .paint     (paint),
      .paint_rgb (paint_rgb),
      .clear     (act_valid && act_op == 2'd2 && act_mask == 5'd0),
      .pset      (pset),
      .pset_n    (pset_n),
      .leds      (game_mode ? game_leds : leds),
      .lvl_r     (lvl_r),
      .lvl_g     (lvl_g),
      .lvl_b     (lvl_b),
      .pal       (pal),
      .dout      (pix_data)
  );

  // ---------------------------------------------------------------------
  // The outputs
  // ---------------------------------------------------------------------

  // Changes level with every accepted word
  reg         heard_t;

  always @(posedge clk)
    if (!rst_s) heard_t <= 1'b0;
    else if (heard) heard_t <= ~heard_t;

  // The LEDs, or the class of the last word and "there has been one"; in
  // game mode, the game's LEDs
  // (a RAM that failed its test shows as class 15, not valid, until a word is heard)
  wire [4:0]  cls  = (bist_fail && lastk == 4'd0) ? 5'b01111 : {|lastk, lastk};
  wire [4:0]  view = game_mode ? game_leds : cview ? cls : leds;

  // Outside the game, a tone for every accepted word, if the flash asks
  tv_beep beeper (
      .clk       (clk),
      .rst_n     (rst_c),
      .en        ((beep | prog) & ~game_mode),
      .words     (beep),
      .frame_tick(frame_tick),
      .heard     (heard),
      .lastk     (lastk),
      .ptone     (ptone),
      .plen      (paint_rgb[23:16]),
      .phalf     (paint_rgb[15:8]),
      .tone      (beep_tone)
  );

  // The debug stream has uo_out[7], or uo_out[3] if the flash says so
  wire        dbg7 = debug_mode & ~cfg_dbg_pin;
  wire        dbg3 = debug_mode &  cfg_dbg_pin;

  // The strobe (or, if the flash asks, a tone per word and the programs'
  // tones); the debug stream when that is on; else, in game mode, the
  // game's tone
  wire        out7 = dbg7 ? dbg_tx : game_mode ? game_tone : (beep | prog) ? beep_tone : heard_t;

  // The first two LED pins can be the pixels' data and the debug stream
  wire        out2 = cfg_pixels ? pix_data : view[0];
  wire        out3 = dbg3       ? dbg_tx   : view[1];

  // uio[7:6]: held high, or open-drain I2C (driven low or released)
  wire [1:0]  i2c_out = cfg_display ? 2'b00                : 2'b11;
  wire [1:0]  i2c_oe  = cfg_display ? {~i2c_sda, ~i2c_scl} : 2'b11;

  // In the RAM test mode: the RAM's output; the three chip selects high,
  // the other bidirectional pins inputs
  // uo_out[7] is low unless ui_in[1] is high.
  assign uo_out  = rt ? r_rdata     : {out7 & ui_in[1], view[4:2], out3, out2, mic_ws, mic_sck};
  assign uio_out = rt ? 8'b11000001 : {i2c_out, dout[3], dout[2], sck,  dout[1], dout[0], cs_n};
  assign uio_oe  = rt ? 8'b11000001 : {i2c_oe,  doe[3],  doe[2],  1'b1, doe[1],  doe[0],  1'b1};

  wire _unused = &{ena, uio_in[7:6], uio_in[3], uio_in[0], f_addr[23:16], 1'b0};

endmodule

`default_nettype wire
