// SPDX-License-Identifier: Apache-2.0
// tv_display alone, with a model of the HT16K33: it takes the commands and
// keeps the display memory, and the testbench looks at what the display
// would show.  Frames are 16,000 clocks here (a transaction takes 15,088).
//
//   make display
`default_nettype none
`timescale 1ns / 1ps

module tb_display;
  reg clk = 0, rst_n = 0, en = 1, frame_tick = 0, game_mode = 0;
  reg lbl_start = 0, lbl_valid = 0;
  reg [7:0] lbl_data = 0;
  reg [7:0] score = 0, best = 0;
  wire scl, sda;
  integer checks = 0, fails = 0, i;

  tv_display dut (.clk(clk), .rst_n(rst_n), .en(en), .frame_tick(frame_tick), .game_mode(game_mode),
                  .lbl_start(lbl_start), .lbl_valid(lbl_valid), .lbl_data(lbl_data),
                  .score(score), .best(best), .scl(scl), .sda(sda));

  always #5 clk = ~clk;
  always begin repeat (15999) @(negedge clk); frame_tick = 1; @(negedge clk); frame_tick = 0; end

  task check(input cond, input [8*60:1] what);
    begin
      checks = checks + 1;
      if (!cond) begin fails = fails + 1; $display("FAIL: %0s (t=%0t)", what, $time); end
    end
  endtask

  task frames(input integer k);
    begin repeat (k) @(posedge frame_tick); repeat (15500) @(negedge clk); end
  endtask

  // ---- the HT16K33: address 70h, commands, and 16 bytes of display memory ----
  reg [7:0] mem [0:15];
  reg osc = 0, on = 0;
  reg [3:0] dim = 0;
  reg in_txn = 0;
  integer nbit = 0, nbyte = 0, ptr = 0;
  reg [7:0] sh;
  integer t_rise = 0, t_fall = 0;
  always @(negedge sda) if (scl) begin in_txn = 1; nbit = 0; nbyte = 0; end
  always @(posedge sda) if (scl) in_txn = 0;
  always @(posedge scl) begin
    check($time - t_fall >= 800 || t_fall == 0, "SCL low for at least 80 clocks");
    t_rise = $time;
    if (in_txn) begin
      if (nbit < 8) sh = {sh[6:0], sda};
      else check(sda === 1'b1, "SDA released for the acknowledge");
      nbit = nbit + 1;
      if (nbit == 9) begin
        nbit = 0;
        if (nbyte == 0) check(sh == 8'hE0, "address 70h, write");
        else if (nbyte == 1) begin
          if (sh[7:4] == 4'h2) osc = sh[0];
          else if (sh[7:4] == 4'h8) on = sh[0];
          else if (sh[7:4] == 4'hE) dim = sh[3:0];
          else if (sh[7:4] == 4'h0) ptr = sh[3:0];
          else check(0, "a command the HT16K33 has");
        end else begin mem[ptr] = sh; ptr = (ptr + 1) % 16; end
        nbyte = nbyte + 1;
      end
    end
  end
  always @(negedge scl) begin
    check($time - t_rise >= 800, "SCL high for at least 80 clocks");
    t_fall = $time;
  end
  // SDA changes only while SCL is low, except for start and stop
  // (those are the two always blocks above)

  wire [15:0] d0 = {mem[1], mem[0]}, d1 = {mem[3], mem[2]}, d2 = {mem[5], mem[4]}, d3 = {mem[7], mem[6]};

  // ---- a label: up to eight characters as patterns 0x0101 * (index + 1) ----
  task label(input integer n);
    integer k;
    begin
      @(negedge clk); lbl_start = 1; @(negedge clk); lbl_start = 0;
      for (k = 0; k < 16; k = k + 1) begin
        repeat (3) @(negedge clk);
        lbl_data = (k / 2 < n) ? (k / 2 + 1) : 8'h00;       // character c is 0x0101 * (c + 1)
        lbl_valid = 1; @(negedge clk); lbl_valid = 0;
      end
    end
  endtask
  function [15:0] chp(input integer c); chp = 16'h0101 * (c + 1); endfunction
  task shows(input integer first, input integer n, input [8*40:1] what);
    begin
      check(d0 == (first     < n ? chp(first)     : 16'd0) && d1 == (first + 1 < n ? chp(first + 1) : 16'd0) &&
            d2 == (first + 2 < n ? chp(first + 2) : 16'd0) && d3 == (first + 3 < n ? chp(first + 3) : 16'd0), what);
    end
  endtask

  integer n, p;
  initial begin
    for (i = 0; i < 16; i = i + 1) mem[i] = 8'hAA;
    repeat (5) @(negedge clk); rst_n = 1;
    frames(5);
    check(osc && on && dim == 4'hF, "oscillator on, display on, full brightness");
    check(d0 == 0 && d1 == 0 && d2 == 0 && d3 == 0, "blank before the first word");

    // ---- a short word stays where it is ----
    label(3); frames(5); shows(0, 3, "three characters");
    frames(120); shows(0, 3, "three characters do not move");
    label(4); frames(5); shows(0, 4, "four characters");

    // ---- longer words scroll: rest 40 frames, step every 15, rest, start again ----
    for (n = 5; n <= 8; n = n + 1) begin
      label(n); frames(5); shows(0, n, "a long word starts at its start");
      frames(32); shows(0, n, "and rests there");
      // (the display is sent every fourth frame, so it is looked at well
      // inside each step: the first move is 41 frames after the label)
      frames(12);
      for (p = 1; p <= n - 4; p = p + 1) begin
        shows(p, n, "then moves one character at a time");
        if (p < n - 4) frames(16);
      end
      frames(28); shows(n - 4, n, "rests at its end");
      frames(12); shows(0, n, "and starts again");
    end

    // ---- a new word while one scrolls: from its start ----
    label(8); frames(60); label(6); frames(5); shows(0, 6, "a new word starts at its start");

    // ---- an erased label (FFh) is blank ----
    @(negedge clk); lbl_start = 1; @(negedge clk); lbl_start = 0;
    for (i = 0; i < 16; i = i + 1) begin repeat (3) @(negedge clk); lbl_data = 8'hFF; lbl_valid = 1; @(negedge clk); lbl_valid = 0; end
    frames(5);
    check(d0 == 0 && d1 == 0 && d2 == 0 && d3 == 0, "an erased label shows nothing");

    // ---- game mode: best score, a point, this game's score ----
    game_mode = 1;
    best = 8'h00; score = 8'h00; frames(5);
    check(d0 == 16'h0000 && d1 == 16'h403F && d2 == 16'h0000 && d3 == 16'h003F, "0. and 0");
    best = 8'h31; score = 8'h07; frames(5);
    check(d0 == 16'h00CF && d1 == 16'h4006 && d2 == 16'h0000 && d3 == 16'h0007, "31. and 7");
    best = 8'h29; score = 8'h10; frames(5);
    check(d0 == 16'h00DB && d1 == 16'h40EF && d2 == 16'h0006 && d3 == 16'h003F, "29. and 10");
    best = 8'h18; score = 8'h24; frames(5);
    check(d0 == 16'h0006 && d1 == 16'h40FF && d2 == 16'h00DB && d3 == 16'h00E6, "18. and 24");
    best = 8'h05; score = 8'h16; frames(5);
    check(d0 == 16'h0000 && d1 == 16'h40ED && d2 == 16'h0006 && d3 == 16'h00FD, "5. and 16");
    best = 8'h09; score = 8'h03; frames(5);
    check(d1 == 16'h40EF && d3 == 16'h00CF, "9. and 3");
    best = 8'h99; score = 8'h87; frames(5);
    check(d0 == 16'h00EF && d1 == 16'h40EF && d2 == 16'h00FF && d3 == 16'h0007, "99. and 87");

    // ---- not in use: the lines stay released ----
    en = 0; frames(1);
    check(scl === 1'b1 && sda === 1'b1 && !dut.run, "not in use: both lines released");

    $display("%0d checks, %0d failures", checks, fails);
    $finish;
  end
endmodule
`default_nettype wire
