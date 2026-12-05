# The RTL against the reference model, with Icarus Verilog.
#   make          run the stored case in ci/ (microphone samples, flash image) and
#                 compare the trace with ci/expected.txt
#   python check.py ../runs/<name>/weights.npz [frames]
#                 a new case from the training data, checked against tv/hw.py;
#                 SAVE_CI=1 stores it in ci/
SRC = ../src/tt_um_pettit_tiny_voice.v ../src/tv_frontend.v ../src/tv_flash.v ../src/tv_engine.v ../src/tv_ram.v ../src/tv_game.v ../src/tv_debug.v ../src/tv_display.v ../src/tv_pixels.v ../src/tv_bist.v ../src/tv_ramtest.v ../src/tv_beep.v
all:
	cp ci/samples.hex ci/flash.hex .
	iverilog -g2012 -o sim.vvp -I ../src -DTV_BEHAVIORAL_RAM -Ptb.NS=`cat ci/ns.txt` $(SRC) tb.v
	vvp -n sim.vvp `cat ci/plus.txt` > /dev/null
	cmp trace.txt ci/expected.txt && cmp uart.txt ci/uart.txt && cmp disp.txt ci/disp.txt && cmp pix.txt ci/pix.txt && echo "the same: `wc -l < trace.txt` lines, `wc -l < uart.txt` bytes of debug stream"
clean:
	rm -f sim.vvp trace.txt samples.hex flash.hex
.PHONY: all clean

# The hardened netlist against the RTL, with the SRAM macro's own model:
#   make gl NS=3839 [RAMINIT=7]     (PDK_ROOT has gf180mcuD; samples.hex and flash.hex as for `make`)
# Both write ram_writes.txt (every write to the RAM) and pins.txt (every change
# of the outputs); they must be the same.  RAMINIT: random RAM contents at
# power-up instead of zeros.  The netlist is simulated with an ideal clock
# (tools/ideal_clock_netlist.py says why) and a 5 MHz clock, so that every
# cone settles at one unit of delay per cell.  Its flip-flops power up
# random (tools/gl_cells.py); GLDEF=-DFF_INVERT gives the opposite start.
NETLIST ?= ../local_build/pnl/tt_um_pettit_tiny_voice.pnl.v
SC = $(PDK_ROOT)/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/verilog
RAMV = ../macros/gf180mcu_ocd_ip_sram__sram1024x8m8wm1/gf180mcu_ocd_ip_sram__sram1024x8m8wm1.v
NS ?= $(shell cat ci/ns.txt)
PLUS = $(shell cat ci/plus.txt) $(if $(RAMINIT),+raminit=$(RAMINIT),)
GLDEF ?=
G ?= gl
gl:
	mkdir -p $(G)_rtl $(G)_net
	cp samples.hex flash.hex $(G)_rtl/ && cp samples.hex flash.hex $(G)_net/
	iverilog -g2012 -o $(G)_rtl/sim.vvp -I ../src -DTV_BEHAVIORAL_RAM -Ptb.NS=$(NS) $(SRC) tb.v
	python3 ../tools/ideal_clock_netlist.py $(NETLIST) $(G)_net/netlist.v
	python3 ../tools/gl_cells.py $(SC)/gf180mcu_fd_sc_mcu7t5v0.v $(G)_net/cells.v
	iverilog -g2012 -o $(G)_net/sim.vvp -DGL_TEST -DFUNCTIONAL -DUSE_POWER_PINS -DUNIT_DELAY=\#1 -Ptb.NS=$(NS) $(GLDEF) gl_timescale.v $(SC)/primitives.v $(G)_net/cells.v gl_timescale.v $(G)_net/netlist.v $(RAMV) tb.v
	cd $(G)_rtl && vvp -n sim.vvp $(PLUS) > run.log & cd $(G)_net && vvp -n sim.vvp $(PLUS) > run.log; wait
	cmp $(G)_rtl/ram_writes.txt $(G)_net/ram_writes.txt && cmp $(G)_rtl/pins.txt $(G)_net/pins.txt && cmp $(G)_rtl/uart.txt $(G)_net/uart.txt && cmp $(G)_rtl/disp.txt $(G)_net/disp.txt && cmp $(G)_rtl/pix.txt $(G)_net/pix.txt && echo "the same: `wc -l < $(G)_net/ram_writes.txt` RAM writes, `wc -l < $(G)_net/pins.txt` output changes, `wc -l < $(G)_net/uart.txt` bytes of debug stream"
.PHONY: gl

# The memory game alone, with a player that reads the LEDs and answers
game:
	iverilog -g2012 -o game.vvp ../src/tv_game.v tb_game.v
	vvp -n game.vvp | tail -3
.PHONY: game

# The display alone, with a model of the HT16K33
display:
	iverilog -g2012 -o display.vvp ../src/tv_display.v tb_display.v
	vvp -n display.vvp | tail -5
.PHONY: display

# The RAM test alone, with a RAM that has faults
bist:
	iverilog -g2012 -o bist.vvp ../src/tv_bist.v tb_bist.v
	vvp -n bist.vvp | tail -5
.PHONY: bist

# The RAM test mode: the stored flash image with 5Ah in header byte 14; the
# testbench writes and reads the whole RAM through the pins.  (GATES=yes:
# the hardened netlist, as for `make gl`.)
ramtest:
	cp ci/samples.hex .
	sed '15s/.*/5a/' ci/flash.hex > flash.hex
ifeq ($(GATES),yes)
	mkdir -p rt_net
	python3 ../tools/ideal_clock_netlist.py $(NETLIST) rt_net/netlist.v
	python3 ../tools/gl_cells.py $(SC)/gf180mcu_fd_sc_mcu7t5v0.v rt_net/cells.v
	iverilog -g2012 -o rt.vvp -DGL_TEST -DFUNCTIONAL -DUSE_POWER_PINS -DUNIT_DELAY=\#1 -Ptb.NS=$(NS) gl_timescale.v $(SC)/primitives.v rt_net/cells.v gl_timescale.v rt_net/netlist.v $(RAMV) tb.v
else
	iverilog -g2012 -o rt.vvp -I ../src -DTV_BEHAVIORAL_RAM -Ptb.NS=$(NS) $(SRC) tb.v
endif
	vvp -n rt.vvp `cat ci/plus.txt` +ramtest=1 | grep "RAM test mode"
.PHONY: ramtest

# The tone per accepted word alone
beep:
	iverilog -g2012 -o beep.vvp ../src/tv_beep.v tb_beep.v
	vvp -n beep.vvp | tail -3
.PHONY: beep
