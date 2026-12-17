"""Bit layout of the gate-1 shadow boundary (single source of truth).

The RTL lane subsystem `tk2_lanes` is compared with the ISS at exactly the
boundary listed here. Every input is something `lane2.py` / `PinUnit` read from
the rest of the chip (`ChipView`); every output is something the rest of the
chip reads from the lanes or the pin unit (LANE-04, ISS-07). `gen_top.py`
generates `shadow_top.sv` from these tables; `shadow.py` packs and unpacks
the same buses, so the two sides cannot drift apart.

Inventory of ChipView reads in lane2.py (G1-0, grep of `cur.` / `ctx.cur.`):

| ISS read                               | Port                       |
|----------------------------------------|----------------------------|
| cur.cfg.threads[t] (all fields)        | cfg_t  (32-byte thread block, CFG §9a) |
| cur.core.enable_r[t]                   | enable_r_t                 |
| cur.enable_w[t]                        | enable_w_t                 |
| cur.run                                | run                        |
| cur.core.issued[t]                     | req_t (REQ_FIELDS)         |
| cur.core.sig_to[t]                     | sig_t                      |
| cur.fifos.h2t[t].empty_r               | h2t_empty_t                |
| cur.fifos.t2h[t].full_r                | t2h_full_t                 |
| cur.pins.sync / filt (visible_phys)    | internal: tk2_pins (pad_in in) |
| cur.cycle                              | none: RTL uses countdowns (scheduled actions) |
| cur.pad_in                             | pad_in                     |

`cur.cycle` is used by lane2 only to time delayed actions (drv_q, smp_q,
clk_release_at, act_cycle) relative to the current cycle; the RTL keeps
relative counters instead, so it needs no cycle input. `dbg_cycle` is an
output only (VER-04 debug marker: cycle 0 is observed, never assumed).
"""

from __future__ import annotations

N_THREADS = 2

# Request kinds (LaneReq.kind). 0 means "no request" together with valid = 0.
REQ_KINDS = ["set", "xfer", "in", "wait", "waitq", "evclr", "rx_take", "err_clr"]

# (name, width) in packing order, LSB first.
REQ_FIELDS: list[tuple[str, int]] = [
    ("valid", 1),
    ("kind", 3),
    ("timed", 1),
    ("mask", 8),  # SET mask[3:0]; EVCLR / ERR W1C mask[7:0]
    ("val", 4),
    ("oe", 1),
    ("lp", 2),
    ("wait_mask", 5),
    ("wait_tc", 2),
    ("mode", 2),
    ("n", 5),  # XFER bit count 1..16
    ("data", 8),
]
REQ_W = sum(w for _, w in REQ_FIELDS)

CFG_BYTES_PER_THREAD = 32

# Inputs: (name, width, per_thread)
IN_FIELDS: list[tuple[str, int, bool]] = [
    ("cfg", 8 * CFG_BYTES_PER_THREAD, True),
    ("req", REQ_W, True),
    ("enable_w", 1, True),
    ("enable_r", 1, True),
    ("sig", 1, True),
    ("h2t_empty", 1, True),
    ("t2h_full", 1, True),
    ("run", 1, False),
    ("pad_in", 8, False),
]

# Outputs: (name, width, per_thread). All lane outputs are registers (LANE-04);
# pad_out / pad_oe are the pad mux of registered lane state (ISS-07); cfg_ok
# is the combinational enable check of cfg (CFG-06), read by the core.
OUT_FIELDS: list[tuple[str, int, bool]] = [
    ("credit", 2, True),
    ("wake", 1, True),
    ("evf", 5, True),
    ("int_bit", 1, True),
    ("result_valid", 1, True),
    ("result", 16, True),
    ("miss", 1, True),
    ("overrun", 1, True),
    ("arb", 1, True),
    ("trap_req", 1, True),
    ("trap_vec", 7, True),
    ("trap_ev", 1, True),
    ("time", 16, True),
    ("tick", 1, True),
    ("ev_pending", 4, True),
    ("map_lose", 4, True),
    ("cfg_ok", 1, True),
    ("pad_out", 8, False),
    ("pad_oe", 8, False),
    ("vis_raw", 8, False),
    ("vis_filt", 8, False),
    ("dbg_cycle", 16, False),
]


def _expand(fields):
    out = []
    for name, w, per_t in fields:
        if per_t:
            for t in range(N_THREADS):
                out.append((f"{name}_t{t}", w))
        else:
            out.append((name, w))
    return out


IN_FLAT = _expand(IN_FIELDS)
OUT_FLAT = _expand(OUT_FIELDS)
IN_W = sum(w for _, w in IN_FLAT)
OUT_W = sum(w for _, w in OUT_FLAT)


def pack(flat: list[tuple[str, int]], values: dict[str, int]) -> int:
    word = 0
    pos = 0
    for name, w in flat:
        v = values[name]
        if v < 0 or v >= (1 << w):
            raise ValueError(f"{name}={v} does not fit {w} bits")
        word |= v << pos
        pos += w
    return word


def unpack(flat: list[tuple[str, int]], word: int) -> dict[str, int]:
    out = {}
    pos = 0
    for name, w in flat:
        out[name] = (word >> pos) & ((1 << w) - 1)
        pos += w
    return out


def pack_req(req) -> int:
    """LaneReq (or None) -> REQ_W-bit word."""
    if req is None:
        return 0
    v = {
        "valid": 1,
        "kind": REQ_KINDS.index(req.kind),
        "timed": int(bool(req.timed)),
        "mask": req.mask & 0xFF,
        "val": req.val & 0xF,
        "oe": int(bool(req.oe)),
        "lp": req.lp & 3,
        "wait_mask": req.wait_mask & 0x1F,
        "wait_tc": req.wait_tc & 3,
        "mode": req.mode & 3,
        "n": req.n & 0x1F,
        "data": req.data & 0xFF,
    }
    return pack(REQ_FIELDS, v)
