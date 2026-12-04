// SPDX-License-Identifier: Apache-2.0
// Tiny Voice: an I2S microphone in, a keyword spotter, five LEDs out.
//
//   ui_in[0]    microphone SD
//   uo_out[0]   microphone SCK (clk/16)      uo_out[1]  microphone WS (clk/1024)
//   uo_out[6:2] white, yellow, blue, green, red LEDs (bit 2 = red)
//   uo_out[7]   toggles when a word is accepted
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
  wire feat_we, frame_tick, f_start, f_stop, f_valid, r_we, heard;
  wire [3:0] feat_idx;
  wire [7:0] feat_data, f_data, r_wdata, r_rdata;
  wire [23:0] f_addr;
  wire [9:0] r_addr;
  wire [4:0] leds;
  wire mic_sck, mic_ws, cs_n, sck;
  wire [3:0] dout, doe;
  reg heard_t;

  tv_frontend fe (
      .clk(clk), .rst_n(rst_n), .sd(ui_in[0]), .sck(mic_sck), .ws(mic_ws),
      .feat_we(feat_we), .feat_idx(feat_idx), .feat_data(feat_data), .frame_tick(frame_tick)
  );
  tv_engine eng (
      .clk(clk), .rst_n(rst_n),
      .feat_we(feat_we), .feat_idx(feat_idx), .feat_data(feat_data), .frame_tick(frame_tick),
      .f_start(f_start), .f_addr(f_addr), .f_stop(f_stop), .f_valid(f_valid), .f_data(f_data),
      .r_addr(r_addr), .r_we(r_we), .r_wdata(r_wdata), .r_rdata(r_rdata),
      .leds(leds), .heard(heard)
  );
  tv_flash fl (
      .clk(clk), .rst_n(rst_n), .start(f_start), .addr(f_addr), .stop(f_stop),
      .valid(f_valid), .data(f_data), .cs_n(cs_n), .sck(sck), .dout(dout), .doe(doe),
      .din({uio_in[5], uio_in[4], uio_in[2], uio_in[1]})
  );
  tv_ram ram (.clk(clk), .addr(r_addr), .we(r_we), .wdata(r_wdata), .rdata(r_rdata));

  always @(posedge clk)
    if (!rst_n) heard_t <= 1'b0;
    else if (heard) heard_t <= ~heard_t;

  assign uo_out  = {heard_t, leds, mic_ws, mic_sck};
  assign uio_out = {2'b11, dout[3], dout[2], sck, dout[1], dout[0], cs_n};
  assign uio_oe  = {2'b11, doe[3], doe[2], 1'b1, doe[1], doe[0], 1'b1};
  wire _unused = &{ena, ui_in[7:1], uio_in[7:6], uio_in[3], uio_in[0], 1'b0};
endmodule
`default_nettype wire
