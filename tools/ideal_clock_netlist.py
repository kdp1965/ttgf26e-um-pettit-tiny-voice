"""ideal_clock_netlist.py IN.pnl.v OUT.v   A copy of the hardened netlist for
unit-delay simulation, with the clock tree removed: every clock buffer that
drives a clknet_* net is deleted and those nets become `clk`.

With one unit of delay per cell, a flop behind three clock buffers is clocked
two units after one behind a single buffer and samples the first one's new
value: a hold failure that only the simulation has.  The real clock tree's
skew is checked by the timing analysis, not by this simulation."""
import re, sys
src = open(sys.argv[1]).read()
inst = re.compile(r"^ gf180mcu_fd_sc_mcu7t5v0__\w+ \S+ \((?:[^;]*?)\);\n", re.M)
removed = 0
def drop(m):
    global removed
    if re.search(r"\.ZN?\(clknet_\w+\)", m.group(0)):
        removed += 1
        return ""
    return m.group(0)
out = inst.sub(drop, src)
nets = set(re.findall(r"\bclknet_\w+", out))
out = re.sub(r"^\s*wire clknet_\w+;\n", "", out, flags=re.M)
out = re.sub(r"\bclknet_\w+", "clk", out)
open(sys.argv[2], "w").write(out)
print("%d clock buffers removed, %d clock nets joined to clk" % (removed, len(nets)))
