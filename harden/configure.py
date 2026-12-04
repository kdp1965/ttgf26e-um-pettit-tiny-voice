#!/usr/bin/env python3
"""configure.py [--overlay=FILE] - the LibreLane configuration for a local
harden, built the way tt-support-tools' create_user_config does it for a
micro tile: ../src/config.json, then the tile's die, floorplan template and
power grid (tech.py's GF180MCUDTech configuration, copied below), then
recipe.json (this project's own variables, each with a "//" saying why), then
the overlay (one trial's change), last wins.  Writes config_merged.json."""
import json
import os
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TILE_SIZES = {"micro": [0, 0, 151.20, 66.64], "1x1": [0, 0, 346.64, 160.72], "3x4": [0, 0, 1075.76, 736.96], "4x4": [0, 0, 1440.32, 736.96]}
L = "pdk_dir::libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib/gf180mcu_fd_sc_mcu7t5v0__%s.lib"
# tt-support-tools tech.py, GF180MCUDTech.librelane_config (01145c3): Tiny
# Tapeout runs the 5 V cells at 3.3 V
TECH = {
    "VDD_PIN_VOLTAGE": 3.3,
    "LIB_SYNTH": L % "tt_025C_3v30",
    "LIB_FASTEST": L % "ff_n40C_3v60",
    "LIB_SLOWEST": L % "ss_125C_3v00",
    "DEFAULT_CORNER": "nom_tt_025C_3v30",
    "STA_CORNERS": [i + "_" + c for i in ("nom", "min", "max") for c in ("tt_025C_3v30", "ss_125C_3v00", "ff_n40C_3v60")],
    "LIB": {"*_" + c: [L % c] for c in ("tt_025C_3v30", "ss_125C_3v00", "ff_n40C_3v60")},
}
# GF180MCUDTech.micro_librelane_config: the micro tile routes up to Metal3;
# its horizontal Metal3 stripes are its power pins, crossed by the container
# project's Metal4 stripes.  Two pairs of Metal2 stripes tie the Metal1 rails
# together; no cell can be placed under them.
MICRO = {
    "RT_MAX_LAYER": "Metal3",
    "PDN_MULTILAYER": True,
    "PDN_VERTICAL_LAYER": "Metal2",
    "PDN_VWIDTH": 1.6,
    "PDN_VSPACING": 0.56,
    "PDN_VPITCH": 72.24,
    "PDN_VOFFSET": 34.76,
    "PDN_HORIZONTAL_LAYER": "Metal3",
    "PDN_HWIDTH": 1.6,
    "PDN_HSPACING": 1.76,
    "PDN_HPITCH": 30.24,
    "PDN_HOFFSET": 12.6,
}


def load_json(path):
    with open(path, encoding="utf8") as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("//")}


def main():
    info = yaml.safe_load(open(os.path.join(ROOT, "info.yaml")))["project"]
    tiles = info["tiles"]
    cfg = load_json(os.path.join(ROOT, "src", "config.json"))
    # src/config.json's dir:: paths are relative to src/; config_merged.json lives here
    def rebase(v):
        if isinstance(v, str) and v.startswith("dir::"):
            return "dir::../src/" + v[5:]
        if isinstance(v, list):
            return [rebase(i) for i in v]
        if isinstance(v, dict):
            return {k: rebase(i) for k, i in v.items()}
        return v
    cfg = rebase(cfg)
    cfg.update({
        "DESIGN_NAME": info["top_module"],
        "VERILOG_FILES": ["dir::../src/" + s for s in info["source_files"]],
        "DIE_AREA": TILE_SIZES[tiles],
        "FP_DEF_TEMPLATE": "dir::tt_block_%s_pgvdd.def" % tiles,
        "VDD_PIN": "VPWR",
        "GND_PIN": "VGND",
        "RT_MAX_LAYER": "Metal4",
    })
    cfg.update(TECH)
    if tiles == "micro":
        cfg.update(MICRO)
    recipe = os.path.join(HERE, "recipe.json")
    if os.path.exists(recipe):
        cfg.update(load_json(recipe))
    overlay = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--overlay=")), None)
    if overlay:
        cfg.update(load_json(overlay))
    # the tools drop the deprecated FP_PDN_<name> when they set PDN_<name>
    for k in [k for k in cfg if k.startswith("FP_PDN_") and k[3:] in cfg]:
        del cfg[k]
    # the template writes its booleans as 0 / 1
    BOOL_PREFIXES = ("RUN_", "ERROR_ON_", "LINTER_INCLUDE", "DESIGN_REPAIR_", "MAGIC_DEF", "MAGIC_WRITE")
    BOOL_KEYS = ("GRT_ALLOW_CONGESTION", "FP_PDN_MULTILAYER", "PDN_MULTILAYER")
    for k, v in list(cfg.items()):
        if type(v) is int and v in (0, 1) and (k.startswith(BOOL_PREFIXES) or k in BOOL_KEYS):
            cfg[k] = bool(v)
    out = os.path.join(HERE, "config_merged.json")
    with open(out, "w", encoding="utf8") as f:
        json.dump(cfg, f, indent=2)
    print("%s: %s tile %s%s" % (out, info["top_module"], tiles, ", overlay %s" % overlay if overlay else ""))


if __name__ == "__main__":
    main()
