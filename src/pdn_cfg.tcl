# The flow's own power grid, plus vias from the Metal4 stripes down to the
# SRAM macros' power pins, which are on Metal3.
source $::env(SCRIPTS_DIR)/openroad/common/pdn_cfg.tcl
add_pdn_connect -grid macro -layers "Metal3 Metal4"
