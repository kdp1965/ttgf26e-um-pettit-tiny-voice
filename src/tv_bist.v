// SPDX-License-Identifier: Apache-2.0
//
// tv_bist: a test of the 1 KB RAM, run once after every reset.
//
// Everything the chip does goes through the RAM, and a RAM that is not
// working shows only as a chip that recognizes nothing.  So before the rest
// of the chip is let out of reset, this block writes and reads back every
// byte and keeps what it found: whether anything was wrong, how many reads
// were wrong, the first address that was, and which of the eight data bits
// ever were.  The debug stream sends that as its first packet, and the
// class view of the outputs shows a failure too (see the top level).
//
// The test is a "March C-", done twice.  With D a pattern and ~D its
// opposite, and every step done to all 1024 addresses before the next:
//
//     1.  going up:    write D
//     2.  going up:    read D,  write ~D
//     3.  going up:    read ~D, write D
//     4.  going down:  read D,  write ~D
//     5.  going down:  read ~D, write D
//     6.  going up:    read D
//
// It finds a bit that is stuck, a bit that cannot change in one direction,
// two bits that affect each other, and an address that reaches the wrong
// byte or more than one.  The first time D is 55h, so that neighboring bits
// of a byte hold opposite values; the second time D is 00h, which also
// leaves the whole RAM zero: the chip then starts from the same state every
// time, not from whatever the RAM held.
//
// A write takes one clock; a read takes two (the data arrives the clock
// after), and the write of steps 2 to 5 goes out in the second.  Both
// passes together are 22,528 clocks: 1.4 ms.
//
// The test never waits for anything, so whatever the RAM does it ends, and
// the chip runs.
`default_nettype none

module tv_bist (
    input  wire        clk,
    input  wire        rst_n,         // synchronous, active low
    output reg         done,          // the test is over: the RAM belongs to the others

    // The RAM (synchronous read: r_rdata follows a read by one clock)
    output wire        r_en,
    output wire        r_we,
    output wire [9:0]  r_addr,
    output wire [7:0]  r_wdata,
    input  wire [7:0]  r_rdata,

    // What it found
    output reg         fail,          // at least one read was wrong
    output reg  [15:0] errs,          // how many were (it stops counting at 65535)
    output reg  [9:0]  first,         // the address of the first one
    output reg  [7:0]  mask           // the data bits that were ever wrong
);

  // ---------------------------------------------------------------------
  // Registers
  // ---------------------------------------------------------------------
  reg         pass;                   // 0: D is 55h, 1: D is 00h
  reg  [2:0]  step;                   // 0 .. 5: steps 1 to 6 above
  reg  [9:0]  addr;                   // the byte in hand
  reg         half;                   // the second clock of a byte that is read

  // ---------------------------------------------------------------------
  // The step in hand
  // ---------------------------------------------------------------------
  wire [7:0]  d       = pass ? 8'h00 : 8'h55;

  wire        reads   = (step != 3'd0);                     // all but the first
  wire        writes  = (step != 3'd5);                     // all but the last
  wire        down    = (step == 3'd3 || step == 3'd4);

  // Steps 2, 4 and 6 read D; steps 3 and 5 read ~D.  Steps 1, 3 and 5
  // write D; steps 2 and 4 write ~D.
  wire        rd_inv  = (step == 3'd2 || step == 3'd4);
  wire        wr_inv  = (step == 3'd1 || step == 3'd3);
  wire [7:0]  want  = rd_inv ? ~d : d;

  // The byte is finished in this clock
  wire        last_clock = !reads || half;

  // The last byte of the step, and where the next step starts
  wire        last_addr  = down ? (addr == 10'd0) : (addr == 10'd1023);
  wire        next_down  = (step == 3'd2 || step == 3'd3);

  // The RAM: a read in a byte's first clock, the write in its last.
  //
  // Nothing is asked of the RAM while the reset is on.  The macro's model
  // takes the memory as working only once its enable has been seen off and
  // then on ("CEN is not reset, memory is not operational" otherwise), and
  // without this the test would hold the enable on from power-up and read
  // nothing back in its first pass.  (Found in the gate-level simulation,
  // where the macro's own model replaces the plain memory of the RTL one.)
  assign r_en    = rst_n && !done && (!last_clock || writes);
  assign r_we    = last_clock && writes;
  assign r_addr  = addr;
  assign r_wdata = wr_inv ? ~d : d;

  always @(posedge clk) begin
    if (!rst_n) begin
      done  <= 1'b0;
      pass  <= 1'b0;
      step  <= 3'd0;
      addr  <= 10'd0;
      half  <= 1'b0;
      fail  <= 1'b0;
      errs  <= 16'd0;
      first <= 10'd0;
      mask  <= 8'h00;
    end else if (!done) begin

      // The data of the read is here in the byte's second clock
      if (reads && half && r_rdata != want) begin
        fail <= 1'b1;
        mask <= mask | (r_rdata ^ want);
        if (!fail) first <= addr;
        if (errs != 16'hFFFF) errs <= errs + 16'd1;
      end

      // On through the clocks, bytes, steps and passes
      if (!last_clock) half <= 1'b1;
      else begin
        half <= 1'b0;
        if (!last_addr) addr <= down ? addr - 10'd1 : addr + 10'd1;
        else if (step != 3'd5) begin
          step <= step + 3'd1;
          addr <= next_down ? 10'd1023 : 10'd0;
        end else begin
          step <= 3'd0;
          addr <= 10'd0;
          if (pass) done <= 1'b1;
          else pass <= 1'b1;
        end
      end
    end
  end

endmodule

`default_nettype wire
