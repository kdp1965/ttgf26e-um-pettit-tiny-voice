// SPDX-License-Identifier: Apache-2.0
// 1024 bytes: two of the gf180mcu 512 x 8 SRAM macros.  With TV_BEHAVIORAL_RAM
// (simulation, FPGA) an ordinary synchronous memory instead.
`default_nettype none

module tv_ram (
    input  wire       clk,
    input  wire       en,
    input  wire [9:0] addr,
    input  wire       we,
    input  wire [7:0] wdata,
    output wire [7:0] rdata
);
`ifdef TV_BEHAVIORAL_RAM
  reg [7:0] mem[0:1023];
  reg [7:0] q;
`ifndef SYNTHESIS
  // the reference model starts from zeros; the real memory starts from anything
  integer n;
  initial for (n = 0; n < 1024; n = n + 1) mem[n] = 8'h00;
`endif
  always @(posedge clk) begin
    if (en && we) mem[addr] <= wdata;
    else if (en) q <= mem[addr];
  end
  assign rdata = q;
`else
  wire [7:0] q0, q1;
  reg sel_q;
  always @(posedge clk) if (en && !we) sel_q <= addr[9];
  gf180mcu_fd_ip_sram__sram512x8m8wm1 ram0 (
      .CLK(clk), .CEN(~en | addr[9]), .GWEN(~we), .WEN({8{~we}}), .A(addr[8:0]), .D(wdata), .Q(q0)
  );
  gf180mcu_fd_ip_sram__sram512x8m8wm1 ram1 (
      .CLK(clk), .CEN(~en | ~addr[9]), .GWEN(~we), .WEN({8{~we}}), .A(addr[8:0]), .D(wdata), .Q(q1)
  );
  assign rdata = sel_q ? q1 : q0;
`endif
endmodule
`default_nettype wire
