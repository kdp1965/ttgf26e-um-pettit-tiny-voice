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
`ifdef GL_TEST
  always #100 clk = ~clk;      // unit delays: slow enough for the deepest cone
`else
  always #30 clk = ~clk;
`endif

  wire [7:0] uo, uio_out, uio_oe;
  integer gain = 0;                    // the ui_in[3:2] setting
  integer game = 0;                    // ui_in[4]
  integer debug = 0;                   // ui_in[5]
  integer bank = 0;                    // ui_in[7:6]
  integer cfg = 0;                     // what the flash header's configuration byte asks for
                                       // (the testbench has to know which pins to read)
  initial begin
    if ($value$plusargs("gain=%d", gain)) ;
    if ($value$plusargs("game=%d", game)) ;
    if ($value$plusargs("debug=%d", debug)) ;
    if ($value$plusargs("bank=%d", bank)) ;
    if ($value$plusargs("cfg=%d", cfg)) ;
  end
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
      .ui_in({bank[1:0], debug[0], game[0], gain[1:0], 1'b0, sd}), .uo_out(uo), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),
      .ena(1'b1), .clk(clk), .rst_n(rst_n)
  );

  // ---- the microphone: 24-bit words, MSB first one SCK after WS falls (samples.hex) ----
  reg [23:0] smem[0:NS-1];

  wire sck = uo[0], ws = uo[1];
  integer slot = 40, sn = -1;
  reg ws_d = 1'b0;      // the first sample period has no WS edge: the chip reads zero
  always @(negedge sck) begin
    #2;
    if (!rst_n) begin slot = 40; sn = -1; ws_d = 1'b0; end      // nothing counts before the reset is released
    else if (!ws && ws_d) begin slot = 0; sn = sn + 1; end
    else slot = slot + 1;
    ws_d = ws;
    sd = (sn >= 0 && sn < NS && slot >= 1 && slot <= 24) ? smem[sn][24-slot] : 1'b0;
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

  // ---- what both the RTL and the hardened netlist can show: every write to
  // the RAM (W address data) and every change of the outputs (P clock uo_out[7:2]) ----
  integer fw, fp, cyc = 0, seed, k;
  reg [5:0] uo_d = 6'h3f;
  reg live = 1'b0;
  initial begin
    fw = $fopen("ram_writes.txt", "w");
    fp = $fopen("pins.txt", "w");
    // Until the reset is released the netlist's flip-flops hold anything, so
    // it may clock the microphone and write to the RAM.  The comparison
    // starts at the release: the RAM's contents are set then (random with
    // +raminit, as a real memory's are, otherwise zero) and writes are
    // logged from then on.
    @(posedge rst_n);
    live = 1'b1;
    if (!$value$plusargs("raminit=%d", seed)) seed = 0;
    begin
      for (k = 0; k < 1024; k = k + 1)
`ifdef GL_TEST
        dut.\ram.ram0 .mem[k] = seed ? $random(seed) : 8'h00;
`else
        dut.ram.mem[k] = seed ? $random(seed) : 8'h00;
`endif
    end
  end
  // (pins that carry the debug stream or the pixels' data are left out
  // here: those are decoded below)
  wire dbg_on7 = debug[0] & ~cfg[2], dbg_on3 = debug[0] & cfg[2];
  wire [5:0] uo_p = {uo[7] & ~dbg_on7, uo[6:4], uo[3] & ~dbg_on3, uo[2] & ~cfg[1]};
  always @(negedge clk) begin
    cyc = cyc + 1;
    if (rst_n && uo_p !== uo_d) begin
      $fdisplay(fp, "P %0d %b", cyc, uo_p);
      uo_d = uo_p;
    end
  end

  // ---- the display: an I2C slave that takes anything.  Every transaction
  // must be to address 70h; the three commands must be the HT16K33's
  // oscillator on, display on and brightness; the four characters go to
  // disp.txt whenever they are not what they were ----
  wire scl = uio_oe[6] ? uio_out[6] : 1'b1;      // open drain, pulled up
  wire sda = uio_oe[7] ? uio_out[7] : 1'b1;
  integer fdp, ibits = 0, ibytes = 0, ix;
  reg i_on = 1'b0;
  reg [7:0] ibyte, ibuf [0:15];
  reg [63:0] shown = 64'hx, now_shown;
  initial fdp = $fopen("disp.txt", "w");
  always @(negedge sda) if (scl && cfg[0] && rst_n) begin i_on = 1'b1; ibits = 0; ibytes = 0; end
  always @(posedge scl) if (i_on) begin
    if (ibits < 8) ibyte = {ibyte[6:0], sda};
    else if (sda !== 1'b1) $fdisplay(fdp, "ERROR: the acknowledge bit was driven");
    ibits = ibits + 1;
    if (ibits == 9) begin ibuf[ibytes] = ibyte; ibytes = ibytes + 1; ibits = 0; end
  end
  always @(posedge sda) if (scl && i_on) begin
    i_on = 1'b0;
    if (ibuf[0] !== 8'hE0 || ibits != 1)      // (SCL rises once more for the stop)
       $fdisplay(fdp, "ERROR: address %h, %0d bits over", ibuf[0], ibits - 1);
    else if (ibytes == 2) begin
      if (ibuf[1] !== 8'h21 && ibuf[1] !== 8'h81 && ibuf[1] !== 8'hEF) $fdisplay(fdp, "ERROR: command %h", ibuf[1]);
    end else if (ibytes == 10 && ibuf[1] === 8'h00) begin
      for (ix = 0; ix < 4; ix = ix + 1) now_shown[63 - 16*ix -: 16] = {ibuf[3 + 2*ix], ibuf[2 + 2*ix]};
      if (now_shown !== shown) $fdisplay(fdp, "%h", now_shown);
      shown = now_shown;
    end else $fdisplay(fdp, "ERROR: a transaction of %0d bytes", ibytes);
  end

  // ---- the pixels: 120 bits on uo_out[2], high for 5 clocks (0) or 13 (1),
  // 20 clocks apart; the 15 bytes go to pix.txt whenever they change ----
  integer fpx, p_up = 0, p_n = 0, p_last = 0;
  reg [119:0] p_sh, p_shown = 120'hx;
  initial fpx = $fopen("pix.txt", "w");
  always @(posedge uo[2]) if (cfg[1] && rst_n) begin
    if (p_n != 0 && cyc - p_up != 20) begin
      // a gap: the frame before is complete
      if (p_n != 120) $fdisplay(fpx, "ERROR: a frame of %0d bits", p_n);
      else if (p_sh !== p_shown) begin $fdisplay(fpx, "%h", p_sh); p_shown = p_sh; end
      p_n = 0;
    end
    p_up = cyc;
  end
  always @(negedge uo[2]) if (cfg[1] && rst_n) begin
    if (cyc - p_up != 5 && cyc - p_up != 13) $fdisplay(fpx, "ERROR: high for %0d clocks", cyc - p_up);
    p_sh = {p_sh[118:0], (cyc - p_up) > 9};
    p_n = p_n + 1;
  end

  // ---- the debug stream: 115200 baud, a bit is 142 clocks; every byte goes to uart.txt ----
  wire utx = cfg[2] ? uo[3] : uo[7];
  integer fu, ub;
  reg [7:0] ubyte;
  initial begin
    fu = $fopen("uart.txt", "w");
    @(posedge rst_n);
    forever begin
      @(negedge utx);
      if (debug && rst_n) begin
        repeat (71) @(negedge clk);                 // the middle of the start bit
        for (ub = 0; ub < 8; ub = ub + 1) begin
          repeat (142) @(negedge clk);
          ubyte[ub] = utx;
        end
        repeat (142) @(negedge clk);                // the stop bit
        $fdisplay(fu, "%02x", ubyte);
      end
    end
  end
`ifdef GL_TEST
  always @(posedge dut.\ram.ram0 .CLK) if (live && !dut.\ram.ram0 .CEN && !dut.\ram.ram0 .GWEN) $fdisplay(fw, "W %0d %0d", dut.\ram.ram0 .A, dut.\ram.ram0 .D);
`else
  always @(posedge clk) if (live && dut.ram.en && dut.ram.we) $fdisplay(fw, "W %0d %0d", dut.ram.addr, dut.ram.wdata);
`endif

`ifndef GL_TEST
  // the front end's pass over the 16 bands must be over before the next one starts
  integer pass_len = 0, pass_max = 0;
  always @(posedge clk) begin
    if (dut.fe.st != 4'd0) pass_len = pass_len + 1;
    else begin if (pass_len > pass_max) pass_max = pass_len; pass_len = 0; end
    if (dut.fe.st != 4'd0 && dut.fe.ph == 10'd383) begin $display("ERROR: the front end's pass ran into the next sample"); $finish; end
  end
  final $display("longest front end pass: %0d clocks of 1024", pass_max);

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
  initial f = $fopen("trace.txt", "w");
`endif

  initial begin
    $readmemh("samples.hex", smem);
    #1 $readmemh("flash.hex", fmem, bank * 65536);     // the image is in the bank the pins choose
    repeat (40) @(negedge clk);
    rst_n = 1'b1;
    repeat ((NS + 1) * 1024 + 300000) @(negedge clk);
`ifndef GL_TEST
    $fclose(f);
`endif
    $fclose(fw); $fclose(fp); $fclose(fu); $fclose(fdp); $fclose(fpx);
    $finish;
  end
endmodule
`default_nettype wire
