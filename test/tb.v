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
  integer mute = 0;                    // ui_in[1] low: uo_out[7] must stay low
  integer cfg = 0;                     // what the flash header's configuration byte asks for
                                       // (the testbench has to know which pins to read)
  initial begin
    if ($value$plusargs("gain=%d", gain)) ;
    if ($value$plusargs("game=%d", game)) ;
    if ($value$plusargs("debug=%d", debug)) ;
    if ($value$plusargs("bank=%d", bank)) ;
    if ($value$plusargs("mute=%d", mute)) ;
    if ($value$plusargs("cfg=%d", cfg)) ;
  end
  reg sd = 1'b0;
  reg [3:0] fq = 4'h0;
  reg f_drive = 1'b0;
  // (in the RAM test mode the testbench has ui_in and the three strobes)
  reg rt_on = 1'b0;
  reg [7:0] rt_ui = 8'h00;
  reg [2:0] rt_op = 3'd0;             // {uio_in[4], uio_in[2], uio_in[1]}: address high, address low, write
  wire [7:0] uio_in = rt_on ? {2'b00, 1'b0, rt_op[2], 1'b0, rt_op[1], rt_op[0], 1'b0}
                            : {2'b00, fq[3], fq[2], 1'b0, fq[1], fq[0], 1'b0};
`ifdef GL_TEST
  wire VPWR = 1'b1, VGND = 1'b0;
`endif

  tt_um_pettit_tiny_voice dut (
`ifdef GL_TEST
      .VPWR(VPWR), .VGND(VGND),
`endif
      .ui_in(rt_on ? rt_ui : {bank[1:0], debug[0], game[0], gain[1:0], ~mute[0], sd}), .uo_out(uo), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),
      .ena(1'b1), .clk(clk), .rst_n(rst_n)
  );

  // ---- the microphone: 24-bit words, MSB first one SCK after WS falls (samples.hex) ----
  reg [23:0] smem[0:NS-1];

  wire sck = uo[0], ws = uo[1];
  integer slot = 40, sn = -1;
  reg ws_d = 1'b0;      // the first sample period has no WS edge: the chip reads zero
  // The microphone is whatever the chip has been set for: its word starts
  // `m_first` SCK periods after WS falls (1 is I2S; 33 and on is the right
  // half), and its data comes `m_late` clocks after SCK falls.  With the
  // RTL the model follows the chip's own settings as they change, so that
  // the samples the chip should read are the same whatever the settings:
  // the trace only matches if the chip really uses them.  (+micdly=N: once
  // the chip samples anywhere but at its usual clock, the data is N clocks late.)
  integer micdly = 0, m_first = 1, m_late = 0, bitn;
  initial if ($value$plusargs("micdly=%d", micdly)) ;
  always @(negedge sck) begin
    #2;
`ifndef GL_TEST
    m_first = 1 + $signed(dut.fe.m_off) + (dut.fe.m_right ? 32 : 0);
    m_late  = (dut.fe.m_ph != 4'd0) ? micdly : 0;
`endif
    if (!rst_n) begin slot = 40; sn = -1; ws_d = 1'b0; end      // nothing counts before the reset is released
    else if (!ws && ws_d) begin slot = 0; sn = sn + 1; end
    else slot = slot + 1;
    ws_d = ws;
    bitn = slot - m_first;
    sd <= #(m_late * 60) (sn >= 0 && sn < NS && bitn >= 0 && bitn <= 23) ? smem[sn][23-bitn] : 1'b0;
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
  reg mute_bad = 1'b0;
  always @(negedge clk) begin
    cyc = cyc + 1;
    if (mute && rst_n && !rt_on && uo[7] !== 1'b0 && !mute_bad) begin
      $display("ERROR: uo_out[7] high with ui_in[1] low"); mute_bad = 1'b1;
    end
    if (rst_n && uo_p !== uo_d) begin
      $fdisplay(fp, "P %0d %b", cyc, uo_p);
      uo_d = uo_p;
    end
  end

  // ---- the RAM test mode (+ramtest=1, with 5Ah in byte 14 of the flash
  // header): once the chip is in it (its flash clock pin is no longer
  // driven), write every byte through the pins, one operation per clock,
  // read every byte back, then do some of it again slowly, as a person
  // with switches would ----
  integer rtest = 0, ra, rerr = 0, frt;
  function [7:0] rt_pat(input integer a); rt_pat = (a * 7 + 13) ^ (a >> 3); endfunction
  task rt_do(input [2:0] op, input [7:0] b, input integer hold);
    begin rt_op = op; rt_ui = b; repeat (hold) @(negedge clk); end
  endtask
  initial begin
    if ($value$plusargs("ramtest=%d", rtest)) ;
    if (rtest) begin
      @(posedge rst_n);
      wait (uio_oe[3] === 1'b0);
      repeat (10) @(negedge clk);
      rt_on = 1'b1;
      if (uio_oe !== 8'b11000001 || (uio_out & 8'b11000001) !== 8'b11000001) rerr = rerr + 1000000;   // the chip selects must be high
      for (ra = 0; ra < 1024; ra = ra + 1) begin
        rt_do(3'b010, ra[7:0], 1); rt_do(3'b100, {6'd0, ra[9:8]}, 1); rt_do(3'b001, rt_pat(ra), 1);
      end
      for (ra = 0; ra < 1024; ra = ra + 1) begin
        rt_do(3'b010, ra[7:0], 1); rt_do(3'b100, {6'd0, ra[9:8]}, 1); rt_do(3'b000, 8'hxx, 4);
        if (uo !== rt_pat(ra)) rerr = rerr + 1;
      end
      // slowly: every pin held for several clocks, the byte changed only between operations
      for (ra = 1000; ra < 1024; ra = ra + 1) begin
        rt_do(3'b000, ra[7:0], 3); rt_do(3'b010, ra[7:0], 5); rt_do(3'b000, {6'd0, ra[9:8]}, 3); rt_do(3'b100, {6'd0, ra[9:8]}, 5);
        rt_do(3'b000, ~rt_pat(ra), 3); rt_do(3'b001, ~rt_pat(ra), 5); rt_do(3'b000, 8'h00, 6);
        if (uo !== ~rt_pat(ra)) rerr = rerr + 1;
      end
      rt_do(3'b010, 8'd5, 1); rt_do(3'b100, 8'd0, 1); rt_do(3'b000, 8'h00, 5);
      if (uo !== rt_pat(5)) rerr = rerr + 1;          // the slow writes touched nothing else
      // strobes changed one at a time, through every in-between state, as switches are:
      // more than one high is a read, so nothing must change
      rt_do(3'b010, 8'd9, 2); rt_do(3'b100, 8'd0, 2); rt_do(3'b000, 8'hEE, 2);
      rt_do(3'b011, 8'hEE, 3); rt_do(3'b111, 8'hEE, 3); rt_do(3'b110, 8'hEE, 3); rt_do(3'b101, 8'hEE, 3); rt_do(3'b000, 8'hEE, 6);
      if (uo !== rt_pat(9)) rerr = rerr + 1;
      frt = $fopen("ramtest.txt", "w");
      $fdisplay(frt, "RAM test mode: 1024 bytes written and read back through the pins, %0d wrong", rerr);
      $fclose(frt);
      $display("RAM test mode: 1024 bytes written and read back through the pins, %0d wrong", rerr);
      $finish;
    end
  end

  // ---- the display: an I2C slave that takes anything.  Every transaction
  // must be to address 70h; the three commands must be the HT16K33's
  // oscillator on, display on and brightness; the four characters go to
  // disp.txt whenever they are not what they were ----
  // (the lines are taken at the falling clock edge: when the configuration
  // arrives, the pins' level and enable change in the same clock, and with
  // unit gate delays one can be seen before the other for no time at all)
  reg scl = 1'b1, sda = 1'b1;                    // open drain, pulled up
  always @(negedge clk) begin
    scl <= uio_oe[6] ? uio_out[6] : 1'b1;
    sda <= uio_oe[7] ? uio_out[7] : 1'b1;
  end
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

  // ---- the pixels: 120 bits (five pixels) or 168 (seven) on uo_out[2], high
  // for 5 clocks (0) or 13 (1), 20 clocks apart; the bytes go to pix.txt
  // whenever they change ----
  integer fpx, p_up = 0, p_n = 0, p_last = 0;
  reg [167:0] p_sh, p_shown = 168'hx;
  initial fpx = $fopen("pix.txt", "w");
  always @(posedge uo[2]) if (cfg[1] && rst_n) begin
    if (p_n != 0 && cyc - p_up != 20) begin
      // a gap: the frame before is complete
      if (p_n != 120 && p_n != 168) $fdisplay(fpx, "ERROR: a frame of %0d bits", p_n);
      else if (p_sh !== p_shown) begin
        if (p_n == 120) $fdisplay(fpx, "%h", p_sh[119:0]); else $fdisplay(fpx, "%h", p_sh);
        p_shown = p_sh;
      end
      p_n = 0;
    end
    p_up = cyc;
  end
  always @(negedge uo[2]) if (cfg[1] && rst_n) begin
    if (cyc - p_up != 5 && cyc - p_up != 13) $fdisplay(fpx, "ERROR: high for %0d clocks", cyc - p_up);
    p_sh = (p_n == 0) ? {167'd0, (cyc - p_up) > 9} : {p_sh[166:0], (cyc - p_up) > 9};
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
  // ---- tones on uo_out[7]: for every run of equal half periods (two at
  // least), the half period in clocks and how many there were, to tone.txt ----
  integer ft, t_last = 0, t_half = 0, t_n = 0;
  reg uo7_d = 1'b0;
  initial ft = $fopen("tone.txt", "w");
  always @(negedge clk) begin
    if (rst_n && !dbg_on7 && !rt_on && uo[7] !== uo7_d) begin
      if (cyc - t_last == t_half) t_n = t_n + 1;
      else begin
        if (t_n >= 2 && t_half < 40000) $fdisplay(ft, "%0d %0d", t_half, t_n);
        t_half = cyc - t_last;
        t_n = 1;
      end
      t_last = cyc;
    end
    uo7_d = uo[7];
  end
`ifdef GL_TEST
  always @(posedge dut.\ram.ram0 .CLK) if (live && !dut.\ram.ram0 .CEN && !dut.\ram.ram0 .GWEN) $fdisplay(fw, "W %0d %0d", dut.\ram.ram0 .A, dut.\ram.ram0 .D);
`else
  always @(posedge clk) if (live && dut.ram.en && dut.ram.we) $fdisplay(fw, "W %0d %0d", dut.ram.addr, dut.ram.wdata);
`endif

`ifndef GL_TEST
  // say when the chip takes a microphone timing from the flash
  always @(dut.fe.m_off or dut.fe.m_right or dut.fe.m_ph) if (rst_n)
    $display("microphone timing set: the word starts in SCK period %0d, bits taken at clock %0d; the model's data is %0d clocks late",
             1 + $signed(dut.fe.m_off) + (dut.fe.m_right ? 32 : 0), 7 ^ dut.fe.m_ph, (dut.fe.m_ph != 4'd0) ? micdly : 0);

  // the front end's pass over the 16 bands must be over before the next one starts
  integer pass_len = 0, pass_max = 0;
  reg frame_seen = 1'b0;
  always @(posedge clk) begin
    if (dut.fe.st != 4'd0) pass_len = pass_len + 1;
    else begin if (pass_len > pass_max) pass_max = pass_len; pass_len = 0; end
    if (dut.fe.st != 4'd0 && dut.fe.rel == 6'd22 && dut.fe.ph[3:0] == 4'd15 && !frame_seen) begin $display("ERROR: the front end's pass ran into the next sample"); $finish; end
    frame_seen <= dut.fe.frame_tick ? 1'b1 : (dut.fe.st == 4'd0) ? 1'b0 : frame_seen;      // (the settings may move the point once, at a frame's end)
  end
  final $display("longest front end pass: %0d clocks of 1024", pass_max);

  // the engine must be waiting again before the next frame starts
  integer eng_len = 0, eng_max = 0;
  always @(posedge clk) begin
    if (dut.eng.st != 5'd0) begin
      eng_len = eng_len + 1;
      if (dut.fe.frame_tick && rst_n) begin $display("ERROR: the engine was still busy when the next frame started"); $finish; end
    end else begin if (eng_len > eng_max) eng_max = eng_len; eng_len = 0; end
  end
  final $display("longest engine run: %0d clocks of 327680", eng_max);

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
    if (t_n >= 2 && t_half < 40000) $fdisplay(ft, "%0d %0d", t_half, t_n);
    $fclose(fw); $fclose(fp); $fclose(fu); $fclose(fdp); $fclose(fpx); $fclose(ft);
    $finish;
  end
endmodule
`default_nettype wire
