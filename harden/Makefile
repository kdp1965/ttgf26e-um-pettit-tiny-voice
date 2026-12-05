# Harden tt_um_pettit_tiny_voice on this machine with LibreLane.
#
#   make harden TAG=t1 [OVERLAY=trial.json] [TO=OpenROAD.GlobalRouting]
#   make synth  TAG=s1          synthesis only: runs/s1/*-yosys-synthesis/reports/stat.rpt
#   make status RUN=runs/t1 ; make clean
#
# LibreLane and the tools come from the dev shell of a LibreLane checkout
# (LIBRELANE, 3.0 or newer for the PDN_* names), the PDK from PDK_ROOT.
# Results: runs/<tag>/final/.
LIBRELANE ?= $(HOME)/projects/tiny_tapeout/librelane
export PDK_ROOT ?= $(HOME)/projects/fossi
TAG ?= $(shell date +%Y%m%d-%H%M%S)
TO ?=
OVERLAY ?=
CONF = $(if $(OVERLAY),--overlay=$(OVERLAY),)
# (this directory is on the Python path for the chip art's plugin, librelane_plugin_tiny_voice_art.py)
FLOW = PYTHONPATH=$(CURDIR) librelane --pdk-root $(PDK_ROOT) --pdk gf180mcuD --hide-progress-bar --run-tag $(TAG)

ifeq ($(IN_NIX_SHELL),)
NIX_RUN = nix-shell $(LIBRELANE)/shell.nix --run
else
NIX_RUN = sh -c
endif

harden:
	$(NIX_RUN) "python3 configure.py $(CONF) && $(FLOW) $(if $(TO),--to $(TO),) config_merged.json"

synth:
	$(NIX_RUN) "python3 configure.py $(CONF) && $(FLOW) --to Yosys.Synthesis config_merged.json"

RUN ?=
status:
	python3 status.py $(RUN)

clean:
	rm -rf runs config_merged.json

.PHONY: harden synth status clean

# Copy a run's GDS, LEF and powered netlist to ../local_build/, which is what
# the gds workflow publishes and prechecks:  make promote RUN=runs/s1
# (KLayout's GDS: Magic's has the SRAM macro's inner cells as extra top cells)
TOP = tt_um_pettit_tiny_voice
promote:
	@test -f $(RUN)/final/gds/$(TOP).gds || (echo "no final GDS in '$(RUN)'"; exit 1)
	mkdir -p ../local_build/gds ../local_build/lef ../local_build/pnl
	cp $(RUN)/final/klayout_gds/$(TOP).klayout.gds ../local_build/gds/$(TOP).gds
	cp $(RUN)/final/lef/$(TOP).lef ../local_build/lef/
	cp $(RUN)/final/pnl/$(TOP).pnl.v ../local_build/pnl/

.PHONY: promote

# Calvin (art/calvin.png, one pixel per 0.5 um of Metal4) at his place in the
# upper left of the block, and the keep-out cut under him: macros/CALVIN/.
# The keep-out is ten rows by 55 sites, on the row and site grid, between
# the first and second pairs of power stripes from the left (their edges at x = 23.78 and 57.75).
art:
	$(NIX_RUN) "cd .. && python3 tools/chip_art.py --image art/calvin.png --origin 26.16 659.91 --keepout 25.76 658.56 56.56 697.76 --out macros/CALVIN"
.PHONY: art
