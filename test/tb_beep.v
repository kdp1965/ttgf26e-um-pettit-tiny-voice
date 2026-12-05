// SPDX-License-Identifier: Apache-2.0
// tv_beep alone: a tone of the class's pitch for ten frames per accepted word.
//
//   make beep
`default_nettype none
`timescale 1ns / 1ps

module tb_beep;
  reg clk = 0, rst_n = 0, en = 1, frame_tick = 0, heard = 0;
  reg [3:0] lastk = 0;
  wire tone;
  integer checks = 0, fails = 0, k, t0, t1, edges;

  tv_beep dut (.clk(clk), .rst_n(rst_n), .en(en), .frame_tick(frame_tick), .heard(heard), .lastk(lastk), .tone(tone));

  always #5 clk = ~clk;
  // frames of 100,000 clocks here (327,680 on the chip): several periods of every tone
  always begin repeat (99999) @(negedge clk); frame_tick = 1; @(negedge clk); frame_tick = 0; end
  always @(tone) edges = edges + 1;

  task check(input cond, input [8*60:1] what);
    begin
      checks = checks + 1;
      if (!cond) begin fails = fails + 1; $display("FAIL: %0s (class %0d)", what, k); end
    end
  endtask
  task word(input [3:0] c);
    begin @(negedge clk); lastk = c; heard = 1; @(negedge clk); heard = 0; end
  endtask

  initial begin
    repeat (5) @(negedge clk); rst_n = 1;
    repeat (3) @(posedge frame_tick);
    check(tone === 1'b0, "silent until a word");
    for (k = 2; k < 16; k = k + 1) begin
      word(k);
      @(posedge tone); t0 = $time; @(negedge tone); t1 = $time;
      check((t1 - t0) / 10 == (40 - k) * 512, "the half period is the class's");
      repeat (9) @(posedge frame_tick);
      check(dut.left != 0, "still sounding in the tenth frame");
      @(posedge frame_tick); repeat (3) @(negedge clk);
      check(dut.left == 0 && tone === 1'b0, "silent after ten frames");
      edges = 0; repeat (2) @(posedge frame_tick);
      check(edges == 0, "and stays silent");
    end
    // a second word during a tone starts its own
    k = 5; word(5); repeat (3) @(posedge frame_tick); k = 9; word(9);
    @(posedge tone); t0 = $time; @(negedge tone); t1 = $time;
    check((t1 - t0) / 10 == (40 - 9) * 512, "a word during a tone starts its own");
    repeat (11) @(posedge frame_tick);
    // not wanted: nothing
    en = 0; edges = 0; word(4); repeat (3) @(posedge frame_tick);
    check(edges == 0 && tone === 1'b0, "nothing when it is off");
    $display("%0d checks, %0d failures", checks, fails);
    $finish;
  end
endmodule
`default_nettype wire
