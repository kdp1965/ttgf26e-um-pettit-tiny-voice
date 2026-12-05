# The RTL against the reference model, with Icarus Verilog.
#   make          run the stored case in ci/ (microphone samples, flash image) and
#                 compare the trace with ci/expected.txt
#   python check.py ../runs/<name>/weights.npz [frames]
#                 a new case from the training data, checked against tv/hw.py;
#                 SAVE_CI=1 stores it in ci/
SRC = ../src/tt_um_pettit_tiny_voice.v ../src/tv_frontend.v ../src/tv_flash.v ../src/tv_engine.v ../src/tv_ram.v
all:
	cp ci/samples.hex ci/flash.hex .
	iverilog -g2012 -o sim.vvp -I ../src -DTV_BEHAVIORAL_RAM -Ptb.NS=`cat ci/ns.txt` $(SRC) tb.v
	vvp -n sim.vvp > /dev/null
	cmp trace.txt ci/expected.txt && echo "the same: `wc -l < trace.txt` lines"
clean:
	rm -f sim.vvp trace.txt samples.hex flash.hex
.PHONY: all clean
