"""Bit layout of the gate-2 shadow boundary: `tk2_cluster` (core, IMEM, DMEM,
lanes, pin unit) against the ISS.

Inputs are what the ISS core and lanes read from blocks that gate 3 builds
(configuration storage, FIFOs) or from outside the chip (host ENABLE, RUN,
pads). Everything the gate-1 boundary took from the ISS core (requests, SIG,
registered ENABLE) is now produced by the RTL core and compared instead.

Inventory of ChipView reads in iss2.Core beyond the gate-1 list (layout.py):

| ISS read                                  | Port                         |
|-------------------------------------------|------------------------------|
| cur.fifos.h2t[t].entries[0] (PULL)        | h2t_byte_t, h2t_last_t, h2t_cmd_t |
| cur.fifos.h2t[t].empty_r / t2h.full_r     | h2t_empty_t, t2h_full_t (as gate 1) |
| cur.imem                                  | IMEM array: loaded by backdoor (host link is gate 3) |
| cur.dmem                                  | DMEM array: backdoor, compared every cycle |
| cur.pins.map_losers                       | internal (tk2_pins)          |
| cur.cfg.threads[t]                        | cfg_t (as gate 1)            |

Core outputs that the ISS commits at the end of a step (FIFO pop/push, DMEM
store, configuration write, which thread executed) are combinational strobes
of the X cycle in the RTL. The generated wrapper registers them (wrapper only,
not part of the design) so that they are compared one cycle later with the
ISS CoreState fields of the step that produced them.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout import N_THREADS, OUT_FIELDS as G1_OUT, REQ_W, _expand, pack, pack_req, unpack  # noqa: F401

CFG_BYTES_PER_THREAD = 32

IN_FIELDS: list[tuple[str, int, bool]] = [
    ("cfg", 8 * CFG_BYTES_PER_THREAD, True),
    ("enable_w", 1, True),
    ("h2t_empty", 1, True),
    ("t2h_full", 1, True),
    ("h2t_byte", 8, True),
    ("h2t_last", 1, True),
    ("h2t_cmd", 1, True),
    ("run", 1, False),
    ("pad_in", 8, False),
]

# Thread state fields (thread_st_t) in packing order, LSB first.
THREAD_FIELDS: list[tuple[str, int]] = [
    ("pc", 7),
    ("regs", 32),
    ("z", 1),
    ("c", 1),
    ("last", 1),
    ("cmd", 1),
    ("evf", 5),
    ("wreason", 3),
    ("lane_in", 1),
    ("under", 1),
    ("map_err", 1),
    ("cfg_err", 1),
    ("ill", 1),
    ("time_latch", 8),
]
THREAD_W = sum(w for _, w in THREAD_FIELDS)
WAIT_REASONS = ["", "fifo_pull", "fifo_push", "mfs_rx", "lane"]

OUT_FIELDS: list[tuple[str, int, bool]] = list(G1_OUT) + [
    ("req", REQ_W, True),
    ("sig", 1, True),
    ("enable_r", 1, True),
    ("th", THREAD_W, True),
    ("parity", 1, False),
    # strobes of the previous cycle (wrapper registers)
    ("x_valid", 1, False),
    ("x_thread", 1, False),
    ("fifo_pop", 1, True),
    ("fifo_push", 1, True),
    ("push_tag", 2, False),
    ("push_data", 8, False),
    ("cfg_we", 1, False),
    ("cfg_thread", 1, False),
    ("cfg_spr", 4, False),
    ("cfg_wdata", 8, False),
    ("dmem_we", 1, False),
    ("dmem_addr", 6, False),
    ("dmem_wdata", 8, False),
]

IN_FLAT = _expand(IN_FIELDS)
OUT_FLAT = _expand(OUT_FIELDS)
IN_W = sum(w for _, w in IN_FLAT)
OUT_W = sum(w for _, w in OUT_FLAT)
