// SPDX-License-Identifier: Apache-2.0
//
// Tiny Voice: an I2S microphone in, a keyword spotter, five LEDs out.
//
//   ui_in[0]     microphone SD
//   ui_in[1]     what uo_out[6:2] shows: 0 the LEDs, 1 the class of the last word
//   ui_in[3:2]   microphone gain: 0 x1, 1 x4, 2 x16, 3 x64
//
//   uo_out[0]    microphone SCK (clk/16)
//   uo_out[1]    microphone WS (clk/1024)
//   uo_out[6:2]  five LEDs (with the color words: bit 2 red, then green, blue,
//                yellow, white); or with ui_in[1] high, [5:2] the class number
//                of the last word accepted and [6] high once there has been one
//   uo_out[7]    changes level every time a word is accepted: the strobe for
//                either view
//
//   uio          QSPI flash with the weights, on the pinout of the Tiny Tapeout
//                QSPI PMOD: [0] CS, [1] D0, [2] D1, [3] SCK, [4] D2, [5] D3;
//                [6] and [7], the PMOD's RAM selects, are held high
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
      .rst_n     (rst_s),
      .sd        (ui_in[0]),
      .gain      (ui_in[3:2]),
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
      .rst_n     (rst_s),
      .feat_base (feat_base),
      .frame_tick(frame_tick),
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
      .heard     (heard)
  );

  tv_flash fl (
      .clk  (clk),
      .rst_n(rst_s),
      .start(f_start),
      .addr (f_addr),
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

  // The engine has the RAM whenever it asks; the front end waits
  tv_ram ram (
      .clk  (clk),
      .en   (e_req | m_req),
      .addr (e_req ? e_addr  : m_addr),
      .we   (e_req ? e_we    : m_we),
      .wdata(e_req ? e_wdata : m_wdata),
      .rdata(r_rdata)
  );

  // ---------------------------------------------------------------------
  // The outputs
  // ---------------------------------------------------------------------

  // Changes level with every accepted word
  reg         heard_t;

  always @(posedge clk)
    if (!rst_s) heard_t <= 1'b0;
    else if (heard) heard_t <= ~heard_t;

  // The LEDs, or the class of the last word and "there has been one"
  wire [4:0]  view = ui_in[1] ? {|lastk, lastk} : leds;

  assign uo_out  = {heard_t, view, mic_ws, mic_sck};
  assign uio_out = {2'b11, dout[3], dout[2], sck,  dout[1], dout[0], cs_n};
  assign uio_oe  = {2'b11, doe[3],  doe[2],  1'b1, doe[1],  doe[0],  1'b1};

  wire _unused = &{ena, ui_in[7:4], uio_in[7:6], uio_in[3], uio_in[0], 1'b0};

endmodule

`default_nettype wire
