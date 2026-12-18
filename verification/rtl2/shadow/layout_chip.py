"""Bit layout of the full-chip lockstep boundary: `tk2_chip` (SPI host link +
tk2_soc) against the ISS.

Inputs are the Tiny Tapeout pins. Outputs are the pins, every gate-3
observation field of tk2_soc (layout3.OUT_FIELDS, same positions), and probes
of the host-operation port that the command layer drives. The harness turns
the probed operations of a cycle into ISS host operations of the same cycle,
so the ISS runs the transactions the RTL decoded, and a separate SPI-level
checker compares the bytes the host receives with the ISS.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout import _expand, pack, unpack  # noqa: E402,F401
from layout3 import OUT_FIELDS as G3_OUT  # noqa: E402

IN_FIELDS: list[tuple[str, int, bool]] = [
    ("ui_in", 8, False),
    ("uio_in", 8, False),
]

# Host-operation probes (tk2_hl_cmd outputs) and byte-layer probes.
PROBES: list[tuple[str, int, bool]] = [
    ("hop_push", 2, False),
    ("hop_push_byte", 8, False),
    ("hop_push_last", 1, False),
    ("hop_push_cmd", 1, False),
    ("hop_pull", 2, False),
    ("hop_cfg_we", 1, False),
    ("hop_cfg_re", 1, False),
    ("hop_cfg_addr", 8, False),
    ("hop_cfg_wdata", 8, False),
    ("hop_cfg_raddr", 8, False),
    ("hop_imem_we", 1, False),
    ("hop_imem_re", 1, False),
    ("hop_imem_addr", 7, False),
    ("hop_imem_wdata", 16, False),
    ("hop_dmem_we", 1, False),
    ("hop_dmem_re", 1, False),
    ("hop_dmem_addr", 6, False),
    ("hop_dmem_wdata", 8, False),
    ("hop_linkerr_set", 4, False),
    ("hl_cs_fall", 1, False),
    ("hl_cs_rise", 1, False),
    ("hl_byte_done", 1, False),
    ("hl_rx_byte", 8, False),
    ("hl_status", 8, False),
]

OUT_FIELDS: list[tuple[str, int, bool]] = list(G3_OUT) + [
    ("uo_out", 8, False),
    ("uio_out", 8, False),
    ("uio_oe", 8, False),
] + PROBES

IN_FLAT = _expand(IN_FIELDS)
OUT_FLAT = _expand(OUT_FIELDS)
IN_W = sum(w for _, w in IN_FLAT)
OUT_W = sum(w for _, w in OUT_FLAT)
