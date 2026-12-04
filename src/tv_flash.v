// SPDX-License-Identifier: Apache-2.0
// A stream of bytes from a QSPI flash: `start` with an address begins a Fast
// Read Quad I/O (EBh) there, and from then on a byte arrives every four
// clocks (SCK is clk/2) until `stop`.  The flash must have its QE bit set.
`default_nettype none

module tv_flash (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        start,
    input  wire [23:0] addr,
    input  wire        stop,
    output wire        pre,        // `valid` will be high in the next clock
    output reg         valid,
    output reg  [7:0]  data,
    output reg         cs_n,
    output reg         sck,
    output reg  [3:0]  dout,
    output reg  [3:0]  doe,
    input  wire [3:0]  din
);
  localparam IDLE = 3'd0, CMD = 3'd1, ADDR = 3'd2, DUMMY = 3'd3, DATA = 3'd4;
  reg [2:0] st;
  reg [2:0] cnt;
  reg [31:0] sh;          // the command bits, then the address and mode nibbles
  reg nib;
  reg [3:0] hi;

  assign pre = (st == DATA) && !sck && nib && !stop;

  always @(posedge clk) begin
    valid <= 1'b0;
    if (!rst_n || stop) begin
      st <= IDLE; cs_n <= 1'b1; sck <= 1'b0; doe <= 4'b0000; dout <= 4'b0000; nib <= 1'b0;
    end else if (st == IDLE) begin
      if (start) begin
        st <= CMD; cs_n <= 1'b0; cnt <= 3'd7;
        sh <= {8'hEB, 24'h000000};
        dout <= 4'b0001;            // EBh, MSB first on D0
        doe <= 4'b0001;
      end
    end else if (!sck) begin
      sck <= 1'b1;                  // rising edge: the flash takes dout, and din is taken here
      if (st == DATA) begin
        nib <= ~nib;
        if (!nib) hi <= din;
        else begin data <= {hi, din}; valid <= 1'b1; end
      end
    end else begin
      sck <= 1'b0;                  // falling edge: the next output
      cnt <= cnt - 3'd1;
      case (st)
        CMD: begin
          if (cnt == 3'd0) begin
            st <= ADDR; cnt <= 3'd7; doe <= 4'b1111;
            sh <= {addr, 8'hFF};    // mode byte FFh: no continuous read
            dout <= addr[23:20];
          end else begin
            sh <= {sh[30:0], 1'b0};
            dout <= {3'b000, sh[30]};
          end
        end
        ADDR: begin
          if (cnt == 3'd0) begin st <= DUMMY; cnt <= 3'd3; doe <= 4'b0000; end
          else begin sh <= {sh[27:0], 4'h0}; dout <= sh[27:24]; end
        end
        DUMMY: if (cnt == 3'd0) begin st <= DATA; nib <= 1'b0; end
        default: ;
      endcase
    end
  end
endmodule
`default_nettype wire
