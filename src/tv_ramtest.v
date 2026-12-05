// SPDX-License-Identifier: Apache-2.0
//
// tv_ramtest: the RAM on the pins, for testing it by hand or by script.
//
// The built-in test (tv_bist) says whether the RAM works; this lets someone
// outside find out how it does not.  The flash header turns it on (byte 14
// = 5Ah); from then until the next reset nothing else in the chip runs and
// the pins mean this:
//
//   ui_in[7:0]     a byte
//   uio_in[1]      high: write the byte at the address
//   uio_in[2]      high: the byte is the address's low 8 bits
//   uio_in[4]      high: the byte's low 2 bits are the address's high 2 bits
//   uo_out[7:0]    the RAM's output: what the last read returned
//
// One of the three at a time.  With none of them high, or more than one
// (as when nothing drives them and they float high), the RAM is read at
// the address, every clock.  So the pins can be changed one at a time, by
// hand: no order of changing them passes through another operation.
//
// The inputs go through two registers, so they may change at any time as
// long as the byte is steady while a strobe is high; holding a strobe for
// many clocks just repeats its operation.  A read's data is on uo_out four
// clocks after the address was set or the strobe went low.
//
// The other pins: uio[0], uio[6] and uio[7] stay high, so that a flash and
// RAM chips on those pins stay deselected; uio[3] and uio[5] are not used.
`default_nettype none

module tv_ramtest (
    input  wire       clk,
    input  wire       en,            // the test mode is on
    input  wire [7:0] ui_in,
    input  wire [2:0] op_in,         // {uio_in[4], uio_in[2], uio_in[1]}: address high,
                                     // address low, write

    // The RAM
    output wire       r_en,
    output wire       r_we,
    output wire [9:0] r_addr,
    output wire [7:0] r_wdata
);

  // Exactly one strobe high; anything else is a read
  localparam OP_WR   = 3'b001;
  localparam OP_LOW  = 3'b010;
  localparam OP_HIGH = 3'b100;

  // The pins, twice registered
  reg  [7:0] b1;
  reg  [7:0] b2;
  reg  [2:0] o1;
  reg  [2:0] o2;

  // The address
  reg  [9:0] addr;

  always @(posedge clk) begin
    b1 <= ui_in;
    b2 <= b1;
    o1 <= en ? op_in : 3'b000;
    o2 <= o1;
    if (o2 == OP_LOW)  addr[7:0] <= b2;
    if (o2 == OP_HIGH) addr[9:8] <= b2[1:0];
  end

  // Every clock is a read or a write at the address
  assign r_en    = en;
  assign r_we    = (o2 == OP_WR);
  assign r_addr  = addr;
  assign r_wdata = b2;

endmodule

`default_nettype wire
