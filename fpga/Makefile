# The design on the Tiny Tapeout FPGA breakout (iCE40UP5K, FabricFox pinout):
#   make                 build/tt_um_pettit_tiny_voice.bin   (yosys, nextpnr-ice40, icepack: OSS CAD Suite on the PATH)
#   make upload          copy it to the board's /bitstreams (mpremote, PORT=/dev/cu.usbmodem...)
# tt_fpga_top.v (with the project's name filled in) and the pin file are tt-support-tools' own.  The 1 KB RAM is a
# block RAM here (TV_BEHAVIORAL_RAM) in place of the SRAM macro, and the RAM's self-test is left out (TV_NO_BIST):
# the whole design no longer fits the UP5K with it.  Nor with the game and the programs together: the game is
# left out too (OMIT=-DTV_NO_GAME) unless OMIT says otherwise; build/..._h30.bin is the last bitstream with the game.
OMIT ?= -DTV_NO_GAME
NAME = tt_um_pettit_tiny_voice
SRC = ../src/$(NAME).v ../src/tv_frontend.v ../src/tv_flash.v ../src/tv_engine.v ../src/tv_ram.v ../src/tv_game.v ../src/tv_debug.v ../src/tv_display.v ../src/tv_pixels.v ../src/tv_bist.v ../src/tv_ramtest.v ../src/tv_beep.v
FREQ ?= 16.384
PORT ?= auto
B = build
all: $(B)/$(NAME).bin
$(B)/$(NAME).bin: tt_fpga_top.v $(SRC) ../src/net_params.vh tt_fpga_fabricfoxv2.pcf
	mkdir -p $(B)
	yosys -q -l $(B)/01-synth.log -DSYNTH -DSYNTHESIS -DTV_BEHAVIORAL_RAM -DTV_NO_BIST $(OMIT) -p 'read_verilog -sv -I../src tt_fpga_top.v $(SRC); synth_ice40 -top tt_fpga_top -json $(B)/$(NAME).json'
	nextpnr-ice40 -q -l $(B)/02-nextpnr.log --pcf-allow-unconstrained --seed 10 --freq $(FREQ) --package sg48 --up5k --asc $(B)/$(NAME).asc --pcf tt_fpga_fabricfoxv2.pcf --json $(B)/$(NAME).json
	icepack $(B)/$(NAME).asc $@
upload: $(B)/$(NAME).bin
	mpremote connect $(PORT) cp $< :/bitstreams/$(NAME).bin
clean:
	rm -f $(B)/*
