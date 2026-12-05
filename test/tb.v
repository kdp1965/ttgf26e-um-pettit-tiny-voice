// SPDX-License-Identifier: Apache-2.0
// The whole design with a model of the I2S microphone (samples.hex) and of
// the QSPI flash (flash.hex).  Everything the reference model can predict is
// written to trace.txt: band levels (F), layer outputs (L), scores (S) and the
// LEDs and the last class accepted (D).  test/check.py makes the inputs and compares the trace.
`default_nettype none
`timescale 1ns / 1ps

module tb;
  parameter NS = 16000;
  reg clk = 1'b0, rst_n = 1'b0;
  always #30 clk = ~clk;

  wire [7:0] uo, uio_out, uio_oe;
  reg sd = 1'b0;
  reg [3:0] fq = 4'h0;
  reg f_drive = 1'b0;
  wire [7:0] uio_in = {2'b00, fq[3], fq[2], 1'b0, fq[1], fq[0], 1'b0};
`ifdef GL_TEST
  wire VPWR = 1'b1, VGND = 1'b0;
`endif

  tt_um_pettit_tiny_voice dut (
`ifdef GL_TEST
      .VPWR(VPWR), .VGND(VGND),
`endif
      .ui_in({7'b0, sd}), .uo_out(uo), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),
      .ena(1'b1), .clk(clk), .rst_n(rst_n)
  );

  // ---- the microphone: 24-bit words, MSB first one SCK after WS falls ----
  reg [15:0] smem[0:NS-1];
  wire sck = uo[0], ws = uo[1];
  integer slot = 40, sn = -1;
  reg ws_d = 1'b0;      // the first sample period has no WS edge: the chip reads zero
  always @(negedge sck) begin
    #2;
    if (!ws && ws_d) begin slot = 0; sn = sn + 1; end
    else slot = slot + 1;
    ws_d = ws;
    sd = (sn >= 0 && sn < NS && slot >= 1 && slot <= 16) ? smem[sn][16-slot] : 1'b0;
  end

  // ---- the flash: Fast Read Quad I/O (EBh) only ----
  reg [7:0] fmem[0:(1<<20)-1];
  wire fcs = uio_out[0], fsck = uio_out[3];
  wire [3:0] fd = {uio_out[5], uio_out[4], uio_out[2], uio_out[1]};
  integer fn = 0;
  reg [7:0] fcmd;
  reg [23:0] faddr;
  reg fhi;
  always @(negedge fcs) begin fn = 0; f_drive = 1'b0; end
  always @(posedge fsck) if (!fcs) begin
    if (fn < 8) fcmd = {fcmd[6:0], fd[0]};
    else if (fn < 14) faddr = {faddr[19:0], fd};
    if (fn == 8 && fcmd !== 8'hEB) begin $display("flash: command %h", fcmd); $finish; end
    fn = fn + 1;
  end
  always @(negedge fsck) if (!fcs && fn >= 20) begin
    #5;
    if (fn == 20) fhi = 1'b1;
    fq = fhi ? fmem[faddr][7:4] : fmem[faddr][3:0];
    if (!fhi) faddr = faddr + 24'd1;
    fhi = ~fhi;
  end

  // ---- the trace ----
  integer f, j;
  reg dec_d = 1'b0, act_d = 1'b0;
  always @(posedge clk) begin
    if (dut.fe.st == 4'd9 && dut.fe.idx == 4'd6 && dut.fe.m_req && dut.fe.m_grant) $fdisplay(f, "F %0d %0d", dut.fe.band, dut.fe.level);
    if (dut.eng.st == 4'd6)
      $fdisplay(f, "L %0d %0d %0d", dut.eng.L, dut.eng.o, (dut.eng.L == dut.eng.TV_NL - 1) ? dut.eng.acc : $signed({16'd0, dut.eng.relu}));
    if (dut.eng.st == 4'd9) begin
      $fwrite(f, "S");
      for (j = 0; j <= dut.eng.ncls_m1; j = j + 1) $fwrite(f, " %0d", dut.eng.score[j]);
      $fwrite(f, "\n");
    end
    dec_d <= (dut.eng.st == 4'd9);
    if (dec_d && dut.eng.st == 4'd0) $fdisplay(f, "D %0d %0d", dut.eng.leds, dut.eng.lastk);
    if (dut.eng.st == 4'd14 && dut.eng.f_valid) act_d <= 1'b1;
    if (act_d) begin act_d <= 1'b0; $fdisplay(f, "D %0d %0d", dut.eng.leds, dut.eng.lastk); end
  end

  initial begin
    $readmemh("samples.hex", smem);
    $readmemh("flash.hex", fmem);
    f = $fopen("trace.txt", "w");
    repeat (40) @(negedge clk);
    rst_n = 1'b1;
    repeat ((NS + 1) * 1024 + 300000) @(negedge clk);
    $fclose(f);
    $finish;
  end
endmodule
`default_nettype wire
