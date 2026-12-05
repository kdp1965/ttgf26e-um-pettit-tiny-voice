// The cell library and the netlist have no `timescale: without one, a unit
// delay is whatever the file before them said.  It has to be longer than the
// 100 ps after the clock at which the SRAM model looks at its inputs.
`timescale 1ns / 1ps
