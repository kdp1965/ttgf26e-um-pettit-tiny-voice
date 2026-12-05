// SPDX-License-Identifier: Apache-2.0
// Tiny Voice: an I2S microphone in, a keyword spotter, five LEDs out.
//
//   ui_in[0]    microphone SD
//   ui_in[1]    what uo_out[6:2] shows: 0 the LEDs, 1 the class of the last word
//   uo_out[0]   microphone SCK (clk/16)      uo_out[1]  microphone WS (clk/1024)
//   uo_out[6:2] five LEDs (with the colour words: white, yellow, blue, green, red; bit 2 = red),
//               or with ui_in[1] high: [5:2] the class number of the last word
//               accepted and [6] high once there has been one
//   uo_out[7]   changes level every time a word is accepted: the strobe for either view
//   uio         QSPI flash with the weights, on the Tiny Tapeout QSPI PMOD pinout:
//               [0] CS, [1] D0, [2] D1, [3] SCK, [4] D2, [5] D3, [6] and [7] the RAM selects (held high)
// The clock is 16.384 MHz.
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
  wire frame_tick, f_start, f_stop, f_pre, f_valid, heard;
  wire e_req, e_we, m_req, m_we;
  wire [7:0] f_data, e_wdata, m_wdata, r_rdata;
  wire [23:0] f_addr;
  wire [9:0] e_addr, m_addr, feat_base;
  wire [4:0] leds;
  wire [3:0] lastk;
  wire mic_sck, mic_ws, cs_n, sck;
  wire [3:0] dout, doe;
  reg heard_t;

  // reset through two registers: the reset pin then has a whole clock to
  // reach every register instead of sharing its clock with the pin delay
  reg [1:0] rst_sync;
  always @(posedge clk) rst_sync <= {rst_sync[0], rst_n};
  wire rst_s = rst_sync[1] & rst_n;

  tv_frontend fe (
      .clk(clk), .rst_n(rst_s), .sd(ui_in[0]), .sck(mic_sck), .ws(mic_ws),
      .m_req(m_req), .m_we(m_we), .m_addr(m_addr), .m_wdata(m_wdata),
      .m_grant(m_req & ~e_req), .m_rdata(r_rdata), .feat_base(feat_base), .frame_tick(frame_tick)
  );
  tv_engine eng (
      .clk(clk), .rst_n(rst_s),
      .feat_base(feat_base), .frame_tick(frame_tick),
      .f_start(f_start), .f_addr(f_addr), .f_stop(f_stop), .f_pre(f_pre), .f_valid(f_valid), .f_data(f_data),
      .r_req(e_req), .r_addr(e_addr), .r_we(e_we), .r_wdata(e_wdata), .r_rdata(r_rdata),
      .leds(leds), .lastk(lastk), .heard(heard)
  );
  tv_flash fl (
      .clk(clk), .rst_n(rst_s), .start(f_start), .addr(f_addr), .stop(f_stop),
      .pre(f_pre), .valid(f_valid), .data(f_data), .cs_n(cs_n), .sck(sck), .dout(dout), .doe(doe),
      .din({uio_in[5], uio_in[4], uio_in[2], uio_in[1]})
  );
  // the engine has the RAM whenever it asks; the front end waits
  tv_ram ram (
      .clk(clk), .en(e_req | m_req), .addr(e_req ? e_addr : m_addr),
      .we(e_req ? e_we : m_we), .wdata(e_req ? e_wdata : m_wdata), .rdata(r_rdata)
  );

  always @(posedge clk)
    if (!rst_s) heard_t <= 1'b0;
    else if (heard) heard_t <= ~heard_t;

  wire [4:0] view = ui_in[1] ? {|lastk, lastk} : leds;
  assign uo_out  = {heard_t, view, mic_ws, mic_sck};
  assign uio_out = {2'b11, dout[3], dout[2], sck, dout[1], dout[0], cs_n};
  assign uio_oe  = {2'b11, doe[3], doe[2], 1'b1, doe[1], doe[0], 1'b1};
  wire _unused = &{ena, ui_in[7:2], uio_in[7:6], uio_in[3], uio_in[0], 1'b0};
endmodule
`default_nettype wire
