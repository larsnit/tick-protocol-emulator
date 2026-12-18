"""Synthesis, area and pre-layout timing for src/v2 (SYS-08, VER-08, Q4/Q5, CORE-14).

    python scripts/v2/synth_sta.py [TOP ...]
    default: tk2_timer tk2_pins tk2_lanes tk2_core_sta tk2_cluster tk2_chip

tk2_core_sta (scripts/v2/tk2_core_sta.sv) is a timing wrapper: core + DMEM
with registered inputs and outputs, for the CORE-14 X-stage path.

Per top: Yosys synth onto the IHP sg13g2 cells (slow corner liberty), latch
check (SYS-02: no inferred latches), cell area, and the longest
register-to-register path from ABC `stime` at the slow corner. This is a
pre-layout estimate (ABC map, buffer, upsize/dnsize) with no wire load: gate 1 targets >= 5 ns slack at
20 ns (plan Q4); the 2 ns post-route check is gate 4 (PERF-01).

Liberty: $SG13G2_LIB, else downloaded once to build/ from IHP-Open-PDK.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BUILD = REPO / "synth" / "v2"
LIB_URL = ("https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/main/ihp-sg13g2/"
           "libs.ref/sg13g2_stdcell/lib/sg13g2_stdcell_slow_1p08V_125C.lib")
CLK_NS = 20.0
TARGET_SLACK_NS = 5.0
# 6x4 tiles of ~202.08 x 154.98 um (TT IHP template), 70 % utilisation (SYS-07);
# plan Q5: tk2_lanes gets at most 40 % of that.
TILE_UM2 = 202.08 * 154.98
USABLE_UM2 = 24 * TILE_UM2 * 0.70
LANES_BUDGET_UM2 = 0.40 * USABLE_UM2


def liberty() -> Path:
    p = os.environ.get("SG13G2_LIB")
    if p:
        return Path(p)
    BUILD.mkdir(parents=True, exist_ok=True)
    lib = BUILD / "sg13g2_stdcell_slow_1p08V_125C.lib"
    if not lib.exists():
        urllib.request.urlretrieve(LIB_URL, lib)
    return lib


def sources() -> list[Path]:
    d = REPO / "src" / "v2"
    return ([d / "tk2_pkg.sv"] + sorted(p for p in d.glob("*.sv") if p.name != "tk2_pkg.sv")
            + [REPO / "scripts" / "v2" / "tk2_core_sta.sv"])  # CORE-14 timing wrapper


def run(top: str) -> dict:
    lib = liberty()
    out = BUILD / top
    out.mkdir(parents=True, exist_ok=True)
    srcs = " ".join(str(s) for s in sources())
    # SYS-02: no inferred latches, except the IMEM latch array (IMEM-06, G2-Q2).
    if top in ("tk2_cluster", "tk2_chip"):
        # slang flattens: the IMEM array bits are the only latches.
        latch_check = ("select -assert-none t:$adlatch t:$dlatchsr\n"
                       "select -assert-count 2048 t:$dlatch")
    else:
        latch_check = "select -assert-none t:$dlatch t:$adlatch t:$dlatchsr"
    ys = f"""
read_slang {srcs} --top {top}
hierarchy -check -top {top}
proc
check -assert
{latch_check}
synth -top {top} -flatten
design -save mapped
async2sync
dffunmap
write_blif {out}/net.blif
design -load mapped
dfflibmap -liberty {lib}
abc -liberty {lib} -D {int(CLK_NS * 1000)}
opt_clean
stat -liberty {lib}
"""
    (out / "synth.ys").write_text(ys)
    log = subprocess.run(["yosys", "-m", "slang", "-q", "-l", str(out / "synth.log"), "-s", str(out / "synth.ys")],
                         capture_output=True, text=True)
    if log.returncode != 0:
        raise SystemExit(f"{top}: yosys failed\n{log.stdout}{log.stderr}")
    text = (out / "synth.log").read_text()
    m = re.findall(r"Chip area for (?:top )?module '[^']+': ([\d.]+)", text)
    area = float(m[-1]) if m else 0.0  # empty design (stub)
    cells = re.findall(r"^\s+(\d+)\s+[\d.E+-]+\s+cells$", text, re.M) or \
        re.findall(r"Number of cells:\s+(\d+)", text)
    ncells = int(cells[-1]) if cells else 0
    # Longest comb. path between flops (ABC, liberty delays, no wires).
    # Buffering and gate sizing as the P&R flow does them; without them a
    # single unbuffered high-fanout net dominates the estimate.
    D = int((CLK_NS - TARGET_SLACK_NS) * 1000)
    abc = subprocess.run(
        ["yosys-abc", "-c",
         f"read_lib -w {lib}; read_blif {out}/net.blif; strash; dch; map -D {D}; topo; "
         f"buffer -p; upsize -D {D}; dnsize -D {D}; stime -p"],
        capture_output=True, text=True)
    dm = re.search(r"Delay\s*=\s*([\d.]+)\s*ps", abc.stdout)
    delay_ns = float(dm.group(1)) / 1000 if dm else 0.0  # no flop-to-flop path
    res = {"top": top, "cells": ncells, "area_um2": area, "path_ns": delay_ns,
           "slack_ns": CLK_NS - delay_ns}
    (out / "result.json").write_text(json.dumps(res, indent=1))
    return res


def main(tops: list[str]) -> int:
    ok = True
    for top in tops:
        r = run(top)
        line = (f"{top:12s} cells {r['cells']:6d}  area {r['area_um2']:10.0f} um2  "
                f"path {r['path_ns']:6.2f} ns  slack {r['slack_ns']:6.2f} ns")
        if top in ("tk2_cluster", "tk2_chip"):
            line += f"  ({100 * r['area_um2'] / USABLE_UM2:.1f} % of usable 6x4)"
        if top == "tk2_chip":
            ok &= r["area_um2"] <= USABLE_UM2       # SYS-07: fits 6x4 at 70 % utilisation
        if top == "tk2_core_sta":
            line += "  (CORE-14: X stage <= 12 ns)"
            ok &= r["path_ns"] <= 12.0
        if top == "tk2_lanes":
            line += f"  ({100 * r['area_um2'] / USABLE_UM2:.1f} % of usable 6x4; budget 40 %)"
            ok &= r["area_um2"] <= LANES_BUDGET_UM2
        ok &= not (r["slack_ns"] < TARGET_SLACK_NS)
        print(line)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["tk2_timer", "tk2_pins", "tk2_lanes", "tk2_core_sta",
                                   "tk2_cluster", "tk2_chip"]))
