// SPDX-License-Identifier: Apache-2.0
//
// tv_ram: 1024 bytes, one port.
//
// On the chip, the 1024 x 8 SRAM of Open Circuit Design's 3.3 V SRAM library
// for gf180mcu (macros/).  With TV_BEHAVIORAL_RAM (simulation, FPGA) an
// ordinary synchronous memory instead.
//
// A read's data appears on rdata after the clock edge and then holds until
// the next read: a write, or a clock with `en` low, does not change it.
// Both users of the RAM rely on that.
`default_nettype none

module tv_ram (
    input  wire       clk,
    input  wire       en,            // an access in this clock
    input  wire [9:0] addr,
    input  wire       we,            // the access is a write
    input  wire [7:0] wdata,
    output wire [7:0] rdata
);

`ifdef TV_BEHAVIORAL_RAM

  reg [7:0] mem [0:1023];
  reg [7:0] q;

`ifndef SYNTHESIS

  // The reference model starts from zeros; a real memory starts from anything
  integer n;
  initial for (n = 0; n < 1024; n = n + 1) mem[n] = 8'h00;
`endif

  always @(posedge clk) begin
    if (en && we) mem[addr] <= wdata;
    else if (en) q <= mem[addr];
  end

  assign rdata = q;

`else

  // The macro's controls are active low: CEN enables, GWEN and WEN write
  gf180mcu_ocd_ip_sram__sram1024x8m8wm1 ram0 (
      .CLK (clk),
      .CEN (~en),
      .GWEN(~we),
      .WEN ({8{~we}}),
      .A   (addr),
      .D   (wdata),
      .Q   (rdata)
  );

`endif

endmodule

`default_nettype wire
