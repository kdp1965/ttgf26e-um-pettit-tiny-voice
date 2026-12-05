// SPDX-License-Identifier: Apache-2.0
//
// tv_flash: a stream of bytes from a QSPI flash.
//
// `start` with an address begins a Fast Read Quad I/O (EBh) there:
//
//     8 clocks   the command EBh, one bit at a time on D0
//     6 clocks   the 24-bit address, four bits at a time on D3..D0
//     2 clocks   the mode byte FFh (no continuous read)
//     4 clocks   dummy, the data pins released
//     then       data, two clocks per byte, high nibble first
//
// SCK is clk/2, so from then on a byte arrives every four clocks until
// `stop`, which raises CS and ends the read.  The flash must have its QE bit
// set (Winbond parts ending in -IQ have it set from the factory).
`default_nettype none

module tv_flash (
    input  wire        clk,
    input  wire        rst_n,         // synchronous, active low

    // The reader's side
    input  wire        start,         // one clock: begin a read at addr
    input  wire [23:0] addr,
    input  wire        stop,          // one clock: end the read
    output wire        pre,           // `valid` will be high in the next clock
    output reg         valid,         // one clock: `data` is a new byte
    output reg  [7:0]  data,

    // The flash's side
    output reg         cs_n,
    output reg         sck,
    output reg  [3:0]  dout,          // D3..D0 as outputs
    output reg  [3:0]  doe,           // which of them are driven
    input  wire [3:0]  din            // D3..D0 as inputs
);

  // ---------------------------------------------------------------------
  // States
  // ---------------------------------------------------------------------
  localparam IDLE  = 3'd0;    // CS high
  localparam CMD   = 3'd1;    // the command, on D0
  localparam ADDR  = 3'd2;    // the address and the mode byte, on D3..D0
  localparam DUMMY = 3'd3;    // the dummy clocks
  localparam DATA  = 3'd4;    // data in, until `stop`

  // ---------------------------------------------------------------------
  // Registers
  // ---------------------------------------------------------------------
  reg [2:0]  st;                      // state
  reg [2:0]  cnt;                     // SCK periods left in the state
  reg [31:0] sh;                      // the command bits, then the address and mode nibbles
  reg        nib;                     // the next nibble is a byte's low one
  reg [3:0]  hi;                      // a byte's high nibble, until the low one arrives

  // The byte's low nibble is taken at the next clock edge
  assign pre = (st == DATA) && !sck && nib && !stop;

  always @(posedge clk) begin

    // One-clock signal
    valid <= 1'b0;

    if (!rst_n || stop) begin
      st   <= IDLE;
      cs_n <= 1'b1;
      sck  <= 1'b0;
      doe  <= 4'b0000;
      dout <= 4'b0000;
      nib  <= 1'b0;

    end else if (st == IDLE) begin

      // CS low, and the first command bit (EBh starts with a 1) on D0
      if (start) begin
        st   <= CMD;
        cs_n <= 1'b0;
        cnt  <= 3'd7;
        sh   <= {8'hEB, 24'h000000};
        dout <= 4'b0001;
        doe  <= 4'b0001;
      end

    end else if (!sck) begin

      // SCK rises: the flash takes dout, and din is taken here
      sck <= 1'b1;
      if (st == DATA) begin
        nib <= ~nib;
        if (!nib) hi <= din;
        else begin
          data  <= {hi, din};
          valid <= 1'b1;
        end
      end

    end else begin

      // SCK falls: the next output
      sck <= 1'b0;
      cnt <= cnt - 3'd1;
      case (st)

        // The rest of the command, then the address's top nibble
        CMD: begin
          if (cnt == 3'd0) begin
            st   <= ADDR;
            cnt  <= 3'd7;
            doe  <= 4'b1111;
            sh   <= {addr, 8'hFF};
            dout <= addr[23:20];
          end else begin
            sh   <= {sh[30:0], 1'b0};
            dout <= {3'b000, sh[30]};
          end
        end

        // The other five address nibbles and the two of the mode byte,
        // then the pins are released
        ADDR: begin
          if (cnt == 3'd0) begin
            st  <= DUMMY;
            cnt <= 3'd3;
            doe <= 4'b0000;
          end else begin
            sh   <= {sh[27:0], 4'h0};
            dout <= sh[27:24];
          end
        end

        // Four dummy clocks, then the first nibble is a high one
        DUMMY: if (cnt == 3'd0) begin
          st  <= DATA;
          nib <= 1'b0;
        end

        default: ;
      endcase
    end
  end

endmodule

`default_nettype wire
