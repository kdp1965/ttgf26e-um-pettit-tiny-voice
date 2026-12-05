"""gl_cells.py LIB.v OUT.v   The cell library for the gate-level simulation,
with its plain flip-flops (dffq_*) replaced by ones that power up holding a
random 0 or 1, as real ones do, and that change one time unit after the clock.

The library's own flop starts as X.  Registers this design never resets (it
loads them before it uses them) then stay X in the simulation, because the
logic that loads them is not always X-proof at gate level, although the real
circuit would load a definite value.  A random start tests what matters: that
the result does not depend on what those registers held.  FF_INVERT (a
define) starts every flop with the opposite value."""
import re, sys
lib = open(sys.argv[1]).read()
names = sorted(set(re.findall(r"^module (gf180mcu_fd_sc_mcu7t5v0__dffq_\d+)\(", lib, re.M)))
out = lib
for n in names:
    out = re.sub(r"\b%s\b" % n, n + "__lib", out)
for n in names:
    out += """
module %s( CLK, D, Q, VDD, VSS, VNW, VPW );
  input CLK, D;
  output Q;
  inout VDD, VSS, VNW, VPW;
  reg q;
`ifdef FF_INVERT
  initial q = ~$random;
`else
  initial q = $random;
`endif
  always @(posedge CLK) q <= #1 D;
  assign Q = q;
endmodule
""" % n
open(sys.argv[2], "w").write(out)
print("replaced:", " ".join(names))
