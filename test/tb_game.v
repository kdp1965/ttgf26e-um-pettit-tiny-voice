// SPDX-License-Identifier: Apache-2.0
// tv_game alone, with a player: it reads the sequence from the LEDs as a
// person would, and answers with "accepted word" events.  Frames are 40
// clocks here, not 327,680, so that a game takes milliseconds.
//
//   make game
`default_nettype none
`timescale 1ns / 1ps

module tb_game;
  reg clk = 0, rst_n = 0, en = 1, frame_tick = 0, act_valid = 0, noise = 0, echo = 0;
  reg [1:0] act_op = 0;
  reg [4:0] act_mask = 0;
  wire [4:0] leds;
  wire [7:0] score, best;
  function [7:0] dec(input integer v); dec = ((v / 10) << 4) | (v % 10); endfunction
  wire tone;
  integer TICK = 40;
  integer checks = 0, fails = 0, i, n, r, seedv = 1, repeats = 0;
  reg [1:0] seq [0:63];
  reg [1:0] seq_a [0:63];

  tv_game dut (.clk(clk), .rst_n(rst_n), .en(en), .frame_tick(frame_tick), .echo(echo), .act_valid(act_valid),
               .act_op(act_op), .act_mask(act_mask), .noise(noise), .score(score), .best(best), .leds(leds), .tone(tone));

  always #5 clk = ~clk;
  always begin repeat (TICK - 1) @(negedge clk); frame_tick = 1; @(negedge clk); frame_tick = 0; end
  always @(negedge clk) noise = $random(seedv);

  task check(input cond, input [8*60:1] what);
    begin
      checks = checks + 1;
      if (!cond) begin fails = fails + 1; $display("FAIL: %0s (t=%0t)", what, $time); end
    end
  endtask

  task frames(input integer k);
    begin repeat (k) @(posedge frame_tick); @(negedge clk); end
  endtask

  // a word, as the engine reports it
  task word(input [1:0] op, input [4:0] mask);
    begin @(negedge clk); act_op = op; act_mask = mask; act_valid = 1; @(negedge clk); act_valid = 0; end
  endtask
  task say_on;  word(2'd2, 5'b11111); endtask
  task say_off; word(2'd2, 5'b00000); endtask
  task say(input [1:0] c); word(2'd0, c == 0 ? 5'b00001 : c == 1 ? 5'b00100 : c == 2 ? 5'b01000 : 5'b10000); endtask

  function [1:0] color_of(input [4:0] l);
    color_of = l[2] ? 2'd1 : l[3] ? 2'd2 : l[4] ? 2'd3 : 2'd0;
  endfunction
  function onehot_color(input [4:0] l);
    onehot_color = (l == 5'b00001 || l == 5'b00100 || l == 5'b01000 || l == 5'b10000);
  endfunction

  // watch the sequence being shown: n colors into seq[]
  task watch(output integer count);
    integer quiet;
    begin
      count = 0; quiet = 0;
      while (dut.gs != 4'd6) begin             // until it listens
        @(negedge clk);
        if (dut.gs == 4'd3 && quiet != -1) begin
          check(onehot_color(leds), "a shown color is one LED of the four");
          seq[count] = color_of(leds); count = count + 1; quiet = -1;
        end
        if (dut.gs != 4'd3) quiet = 0;
        if (dut.gs == 4'd3) check(leds != 5'd0, "LED on while a color shows");
        if (dut.gs == 4'd5) check(leds == 5'd0 && !dut.tone_on, "dark and silent before listening");
      end
    end
  endtask

  integer len, t0, t1;
  initial begin
    repeat (5) @(negedge clk); rst_n = 1;
    frames(40);
    check(dut.gs == 4'd0 && onehot_color(leds), "idle: a light running round");

    // ---- words that are not "on" do not start a game ----
    say(2'd1); say_off; word(2'd0, 5'b00010); frames(3);
    check(dut.gs == 4'd0, "idle until on");

    // ---- a game of 40 rounds, played right ----
    say_on;
    for (r = 1; r <= 40; r = r + 1) begin
      watch(n);
      check(n == r, "the sequence is one longer each round");
      for (i = 1; i < n; i = i + 1) if (seq[i] == seq[i-1]) repeats = repeats + 1;
      check(score == dec(r - 1), "the score is the rounds completed so far");
      if (r > 1) for (i = 0; i < r - 1; i = i + 1) check(seq[i] == seq_a[i], "the sequence starts as the round before");
      for (i = 0; i < n; i = i + 1) seq_a[i] = seq[i];
      check(leds == 5'd0 && !dut.tone_on, "dark and silent while it listens");
      // silence, a word that is not a color, and green change nothing
      frames(7); word(2'd0, 5'b00010); word(2'd1, 5'b00001); word(2'd3, 5'b00100); frames(2);
      check(dut.gs == 4'd6 && dut.idx == 0, "silence and other words change nothing");
      for (i = 0; i < n; i = i + 1) begin
        say(seq[i]);
        repeat (12) @(negedge clk);
        check(leds == (seq[i] == 0 ? 5'b00001 : seq[i] == 1 ? 5'b00100 : seq[i] == 2 ? 5'b01000 : 5'b10000), "the heard color flashes");
        check(!dut.tone_on, "no tone while listening");
        frames(3);
      end
      check(dut.gs == 4'd7 || dut.gs == 4'd1 || dut.gs == 4'd2 || dut.gs == 4'd3, "the round is accepted");
    end

    check(repeats > 0, "a color can come twice in a row");
    check(score == 8'h40 && best == 8'h40, "score and best after 40 rounds");

    // ---- round 41: the first color wrong ----
    watch(n);
    say(seq[0] + 2'd1);
    repeat (3) @(negedge clk);
    check(dut.gs == 4'd8 && dut.tone_on && dut.half == 17'd74473, "a wrong color: the buzz");
    frames(60);
    check(dut.gs == 4'd10 && leds == 5'd31, "the LEDs show 31 for a score above that");
    frames(160);
    check(dut.gs == 4'd0, "back to idle after the score");
    check(score == 8'h40 && best == 8'h40, "the score stays after the game");

    // ---- a second game has a different sequence; "off" ends it ----
    say_on; watch(n); say(seq[0]); watch(n); say(seq[0]); frames(8); say(seq[1]); watch(n);     // (words are never closer than 8 frames)
    check(n == 3, "second game: round 3");
    check(score == 8'h02 && best == 8'h40, "second game: its own score, the best kept");
    check(!(seq[0] == seq_a[0] && seq[1] == seq_a[1] && seq[2] == seq_a[2]), "a different sequence in the second game");
    say_off; repeat (3) @(negedge clk);
    check(dut.gs == 4'd0, "off ends the game");

    // ---- with the echo on, a color said right sounds its tone while its LED flashes ----
    echo = 1;
    say_on; watch(n); say(seq[0]);
    repeat (12) @(negedge clk);
    check(dut.tone_on && dut.half == (seq[0] == 0 ? 26426 : seq[0] == 1 ? 39196 : seq[0] == 2 ? 32508 : 19740), "echo: the tone of the color said");
    frames(12);
    check(!dut.tone_on || dut.gs == 4'd3, "echo: only while the LED flashes");
    watch(n); say(seq[0]); repeat (12) @(negedge clk);
    say(seq[1] + 2'd1); repeat (12) @(negedge clk);
    check(dut.gs == 4'd6 && dut.idx == 1, "echo: a word during the tone is ignored");
    frames(12); say(seq[1]); repeat (12) @(negedge clk);
    check(dut.idx == 0 || dut.gs != 4'd6, "echo: and the next color is taken after it");
    say_off; repeat (3) @(negedge clk);
    echo = 0;

    // ---- game mode off: nothing happens ----
    en = 0; say_on; frames(5);
    check(dut.gs == 4'd0, "not in game mode: on does nothing");
    check(score == 8'h00 && best == 8'h40, "leaving game mode clears the score, not the best");
    en = 1;

    // ---- the tones, with frames long enough to hear them: 5000 clocks ----
    TICK = 5000;
    frames(2);
    say_on;
    wait (dut.gs == 4'd3); @(posedge tone); t0 = $time; @(negedge tone); t1 = $time;
    check((t1 - t0) / 10 == (dut.cur == 0 ? 26426 : dut.cur == 1 ? 39196 : dut.cur == 2 ? 32508 : 19740), "the tone's half period is its color's");
    check(leds == (5'd1 << (dut.cur == 0 ? 0 : dut.cur + 1)), "the tone's LED is its color's");

    $display("%0d checks, %0d failures", checks, fails);
    $finish;
  end

  initial begin #20_000_000_000; $display("TIMEOUT in state %0d", dut.gs); $finish; end
endmodule
`default_nettype wire
