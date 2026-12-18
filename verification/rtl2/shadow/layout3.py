"""Bit layout of the gate-3 shadow boundary: `tk2_soc` (cluster, configuration
storage, host FIFOs) against the ISS.

Inputs are the pads and the host-operation port. The ISS host operations of
a step (Chip.host_push / host_pull / host_cfg_write / host_imem_* /
host_dmem_*) become port inputs of the same cycle. State the ISS API changes
directly between steps (Chip.enable / run / soft_reset / dmem / linkerr, the
initial configuration) is copied into the RTL through a backdoor (shadow3.py)
before the cycle; everything else is compared.

Compared every cycle, in addition to gate 2: the configuration bytes of both
threads, ENABLE, CTRL, LINKERR, a configuration read port swept over the whole
map (CFG-03/07), the contents and counts of all four FIFOs (VER-04), the FIFO
heads, and the chip status outputs (RUN, ERR, IRQ, MISS, TICK).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout import _expand, pack, unpack  # noqa: E402,F401
from layout2 import OUT_FIELDS as G2_OUT, THREAD_FIELDS, WAIT_REASONS  # noqa: E402,F401

CFG_BYTES_PER_THREAD = 32

IN_FIELDS: list[tuple[str, int, bool]] = [
    ("pad_in", 8, False),
    ("hop_push", 1, True),
    ("hop_push_byte", 8, True),
    ("hop_push_last", 1, True),
    ("hop_push_cmd", 1, True),
    ("hop_pull", 1, True),
    ("hop_cfg_we", 1, False),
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
]

OUT_FIELDS: list[tuple[str, int, bool]] = list(G2_OUT) + [
    ("cfg", 8 * CFG_BYTES_PER_THREAD, True),
    ("enable_w", 1, True),
    ("ctrl", 6, False),
    ("linkerr", 4, False),
    ("cfg_rdata", 8, False),
    ("h2t_count", 4, True),
    ("t2h_count", 4, True),
    ("h2t_mem", 80, True),
    ("t2h_mem", 80, True),
    ("h2t_rd", 3, True),
    ("t2h_rd", 3, True),
    ("st_run", 1, False),
    ("st_err", 1, False),
    ("st_irq", 1, False),
    ("st_miss", 1, True),
    ("st_tick", 1, True),
    ("dmem_rdata", 8, False),
    ("imem_rdata_q", 16, False),
]

IN_FLAT = _expand(IN_FIELDS)
OUT_FLAT = _expand(OUT_FIELDS)
IN_W = sum(w for _, w in IN_FLAT)
OUT_W = sum(w for _, w in OUT_FLAT)
