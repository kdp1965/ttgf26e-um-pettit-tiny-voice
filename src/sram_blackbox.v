// The 1024 x 8 SRAM macro (macros/), for synthesis: only its ports.
(* blackbox *)
module gf180mcu_ocd_ip_sram__sram1024x8m8wm1 (
    input        CLK,
    input        CEN,
    input        GWEN,
    input  [7:0] WEN,
    input  [9:0] A,
    input  [7:0] D,
    output [7:0] Q,
    inout        VDD,
    inout        VSS
);
endmodule
