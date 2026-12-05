// SPDX-License-Identifier: Apache-2.0
// tv_bist alone, with a RAM that can be given faults: a bit stuck at 0 or
// 1, a bit that cannot rise, an address that reaches another byte, a RAM
// that returns nothing but one value, and a bit that copies its neighbor.
//
//   make bist
`default_nettype none
`timescale 1ns / 1ps

module tb_bist;
  reg clk = 0, rst_n = 0;
  wire done, en, we, fail;
  wire [9:0] addr, first;
  wire [7:0] wdata, mask;
  wire [15:0] errs;
  reg [7:0] q;
  integer checks = 0, fails = 0, i, clocks;

  tv_bist dut (.clk(clk), .rst_n(rst_n), .done(done), .r_en(en), .r_we(we), .r_addr(addr), .r_wdata(wdata),
               .r_rdata(q), .fail(fail), .errs(errs), .first(first), .mask(mask));

  always #5 clk = ~clk;

  // ---- the RAM and its faults ----
  reg [7:0] mem [0:1023];
  integer fault = 0;                  // which fault
  integer fa = 0, fb = 0;             // its address and bit
  reg [9:0] a_eff;
  reg [7:0] d_eff;
  // (like the macro: it does nothing until its enable has been off once)
  reg awake = 0;
  always @(posedge clk) if (!en) awake <= 1;
  always @(posedge clk) if (en && awake) begin
    a_eff = addr;
    if (fault == 4 && addr == fa) a_eff = fa ^ 10'd64;          // an address that reaches another byte
    if (we) begin
      d_eff = wdata;
      if (fault == 1 && a_eff == fa) d_eff[fb] = 1'b0;          // stuck at 0
      if (fault == 2 && a_eff == fa) d_eff[fb] = 1'b1;          // stuck at 1
      if (fault == 3 && a_eff == fa && !mem[a_eff][fb]) d_eff[fb] = 1'b0;   // cannot rise
      if (fault == 6 && a_eff == fa) d_eff[fb] = d_eff[(fb + 1) % 8];       // copies its neighbor
      mem[a_eff] <= d_eff;
    end else q <= (fault == 5) ? 8'hFF : mem[a_eff];            // (5: a RAM that is not there)
  end

  task check(input cond, input [8*60:1] what);
    begin
      checks = checks + 1;
      if (!cond) begin fails = fails + 1; $display("FAIL: %0s (fault %0d at %0d bit %0d: fail %b errs %0d first %0d mask %b)", what, fault, fa, fb, fail, errs, first, mask); end
    end
  endtask

  // one run of the test from reset, with random contents to start from
  integer seed = 5;
  task run;
    begin
      for (i = 0; i < 1024; i = i + 1) mem[i] = $random(seed);
      q = $random(seed);
      awake = 0;
      rst_n = 0; repeat (3) @(negedge clk); rst_n = 1;
      clocks = 0;
      while (!done && clocks < 100000) begin @(negedge clk); clocks = clocks + 1; end
      check(done, "the test ends");
      check(clocks == 22528, "in 22,528 clocks");
      repeat (5) @(negedge clk);
      check(!en, "the RAM is left alone afterwards");
    end
  endtask

  integer t, allzero;
  initial begin
    // ---- a good RAM ----
    fault = 0; run;
    check(!fail && errs == 0 && mask == 0, "a good RAM passes");
    allzero = 1; for (i = 0; i < 1024; i = i + 1) if (mem[i] !== 8'h00) allzero = 0;
    check(allzero, "and is left all zero");

    // ---- single faults at many places ----
    for (t = 0; t < 60; t = t + 1) begin
      fa = (t == 0) ? 0 : (t == 1) ? 1023 : ($random(seed) & 1023);
      fb = t % 8;
      for (fault = 1; fault <= 3; fault = fault + 1) begin
        run;
        check(fail && errs != 0, "a bad bit is found");
        check(first == fa, "at its address");
        check(mask == (8'd1 << fb), "and its bit");
      end
      fault = 6; run;
      check(fail && first == fa && mask == (8'd1 << fb), "a bit that copies its neighbor is found");
      fault = 4; run;
      check(fail && errs != 0, "an address that reaches another byte is found");
      check(first == fa || first == (fa ^ 64), "at one of the two addresses");
    end

    // ---- a RAM that is not there ----
    fault = 5; run;
    check(fail && errs == 16'd8192 && first == 0 && mask == 8'hFF, "a RAM that returns FFh fails 8 of its 10 reads per byte");

    $display("%0d checks, %0d failures", checks, fails);
    $finish;
  end
endmodule
`default_nettype wire
