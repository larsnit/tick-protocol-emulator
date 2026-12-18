"""ISS-master shadow lockstep for the gate-1 lane subsystem (VER-04 at lane level).

Every `tick.iss2.Chip` gets an RTL `tk2_lanes` instance beside it. In each
`Chip.step(pad_in)` for cycle c, before the ISS computes:

1. the lane inputs of cycle c are read from the ISS's committed state (the
   same values `Lane.compute` and `PinUnit.compute` will read) and applied
   to the RTL; combinational logic settles;
2. every RTL output is compared with the ISS state at the start of cycle c
   (`compare_fields`); cycle 0 is compared too, and the RTL's `dbg_cycle`
   must equal `chip.cycle` (cycle 0 observed, never assumed);
3. the RTL takes one clock edge; then the ISS steps.

A mismatch is recorded, comparison of that chip stops, and the test keeps
running; the pytest plugin turns the record into a test failure. Nothing in
the ISS is changed (ISS-03): the hook only reads committed state.
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
from typing import Optional

from tick import iss2
from tick.cfg2 import THREAD0_BASE, THREAD1_BASE, enable_ok

from . import layout
from .build import build

N_PINS = 8

# Fields compared only under a condition: (field, condition field, reason).
# A pad's output value is not on the wire while its OE is 0; the trap vector
# and kind are read by the core only with trap_req (CORE-08).
CONDITIONAL = {
    "trap_vec": "trap_req",
    "trap_ev": "trap_req",
}


class _Lib:
    _lib = None

    @classmethod
    def get(cls):
        if cls._lib is None:
            path = build()
            lib = ctypes.CDLL(str(path))
            lib.tk2_new.restype = ctypes.c_void_p
            lib.tk2_free.argtypes = [ctypes.c_void_p]
            lib.tk2_set.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.tk2_get.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.tk2_clock.argtypes = [ctypes.c_void_p]
            lib.tk2_corrupt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            assert lib.tk2_in_bits() == layout.IN_W, "layout.py and the built model disagree"
            assert lib.tk2_out_bits() == layout.OUT_W, "layout.py and the built model disagree"
            cls._lib = lib
        return cls._lib


class RtlLanes:
    """One Verilator instance of shadow_top (reset applied on creation)."""

    def __init__(self) -> None:
        self.lib = _Lib.get()
        self.h = self.lib.tk2_new()
        self._in_n = (layout.IN_W + 7) // 8
        self._out = ctypes.create_string_buffer((layout.OUT_W + 7) // 8)

    def __del__(self) -> None:
        if getattr(self, "h", None):
            self.lib.tk2_free(self.h)
            self.h = None

    def set_inputs(self, values: dict[str, int]) -> None:
        word = layout.pack(layout.IN_FLAT, values)
        self.lib.tk2_set(self.h, word.to_bytes(self._in_n, "little"))

    def outputs(self) -> dict[str, int]:
        self.lib.tk2_get(self.h, self._out)
        return layout.unpack(layout.OUT_FLAT, int.from_bytes(self._out.raw, "little"))

    def clock(self) -> None:
        self.lib.tk2_clock(self.h)

    def corrupt(self, field_name: str, cycle: int) -> None:
        """Harness self-test only: flip the LSB of an output field from `cycle` on."""
        pos = 0
        for name, w in layout.OUT_FLAT:
            if name == field_name:
                self.lib.tk2_corrupt(self.h, pos, cycle)
                return
            pos += w
        raise KeyError(field_name)


def iss_inputs(chip: "iss2.Chip", pad_in: list[int]) -> dict[str, int]:
    """Lane inputs of the coming cycle, from committed ISS state (layout.py inventory)."""
    raw = chip._cfg.to_bytes()
    v: dict[str, int] = {}
    for t, base in ((0, THREAD0_BASE), (1, THREAD1_BASE)):
        v[f"cfg_t{t}"] = int.from_bytes(bytes(raw[base:base + layout.CFG_BYTES_PER_THREAD]), "little")
        v[f"req_t{t}"] = layout.pack_req(chip.core.issued[t])
        v[f"enable_w_t{t}"] = int(bool(chip._enable_w[t]))
        v[f"enable_r_t{t}"] = int(bool(chip.core.enable_r[t]))
        v[f"sig_t{t}"] = int(bool(chip.core.sig_to[t]))
        v[f"h2t_empty_t{t}"] = int(bool(chip.fifos.h2t[t].empty_r))
        v[f"t2h_full_t{t}"] = int(bool(chip.fifos.t2h[t].full_r))
    v["run"] = int(bool(chip._run))
    v["pad_in"] = sum((p & 1) << i for i, p in enumerate(pad_in))
    return v


def iss_outputs(chip: "iss2.Chip") -> dict[str, int]:
    """ISS values of every compared output at the start of the coming cycle."""
    v: dict[str, int] = {}
    losers = chip.pins.map_losers
    for t in range(2):
        ln = chip.lanes[t]
        v[f"credit_t{t}"] = ln.credit
        v[f"wake_t{t}"] = int(bool(ln.wake))
        v[f"evf_t{t}"] = ln.evf & 0x1F
        v[f"int_bit_t{t}"] = ln.int_bit & 1
        v[f"result_valid_t{t}"] = int(bool(ln.result_valid))
        v[f"result_t{t}"] = ln.result & 0xFFFF
        v[f"miss_t{t}"] = int(bool(ln.miss))
        v[f"overrun_t{t}"] = int(bool(ln.overrun))
        v[f"arb_t{t}"] = int(bool(ln.arb))
        v[f"trap_req_t{t}"] = int(bool(ln.trap_req))
        v[f"trap_vec_t{t}"] = ln.trap_vec & 0x7F
        v[f"trap_ev_t{t}"] = int(bool(ln.trap_ev))
        v[f"time_t{t}"] = ln.timer.time & 0xFFFF
        v[f"tick_t{t}"] = int(bool(ln.tick))
        v[f"ev_pending_t{t}"] = ln.ev_pending & 0xF
        v[f"map_lose_t{t}"] = sum(1 << lp for (tt, lp) in losers if tt == t)
        v[f"cfg_ok_t{t}"] = int(enable_ok(chip._cfg.threads[t]))
    out, oe = chip.pad_out, chip.pad_oe
    v["pad_out"] = sum((o & 1) << i for i, o in enumerate(out))
    v["pad_oe"] = sum((o & 1) << i for i, o in enumerate(oe))
    v["vis_raw"] = sum((chip.pins.sync[p][1] & 1) << p for p in range(N_PINS))
    v["vis_filt"] = sum((1 if sum(chip.pins.filt[p]) >= 2 else 0) << p for p in range(N_PINS))
    v["dbg_cycle"] = chip.cycle & 0xFFFF
    return v


def compare_fields(iss: dict[str, int], rtl: dict[str, int]) -> list[tuple[str, int, int]]:
    """Fields that differ: (name, iss, rtl). Every OUT_FLAT field is checked."""
    diffs = []
    for name, _w in layout.OUT_FLAT:
        a, b = iss[name], rtl[name]
        if name == "pad_out":
            m = iss["pad_oe"] & rtl["pad_oe"]
            a, b = a & m, b & m
        base = name[:-3] if name[-3:-1] == "_t" else name
        cond = CONDITIONAL.get(base)
        if cond is not None:
            cname = cond + name[-3:]
            if not (iss[cname] or rtl[cname]):
                continue
        if a != b:
            diffs.append((name, a, b))
    return diffs


@dataclass
class Mismatch:
    cycle: int
    diffs: list[tuple[str, int, int]]
    inputs: dict[str, int]

    def __str__(self) -> str:
        lines = [f"shadow mismatch at cycle {self.cycle}:"]
        for name, a, b in self.diffs:
            fa = f"{a:#x}" if isinstance(a, int) else repr(a)
            fb = f"{b:#x}" if isinstance(b, int) else repr(b)
            lines.append(f"  {name}: ISS {fa}  RTL {fb}")
        return "\n".join(lines)


@dataclass
class Shadow:
    rtl: RtlLanes = field(default_factory=RtlLanes)
    mismatch: Optional[Mismatch] = None
    compared: int = 0
    checked_fields: set = field(default_factory=set)

    def check(self, chip: "iss2.Chip", pad_in: list[int]) -> None:
        if self.mismatch is not None:
            return
        ins = iss_inputs(chip, pad_in)
        self.rtl.set_inputs(ins)
        rtl = self.rtl.outputs()
        iss = iss_outputs(chip)
        diffs = compare_fields(iss, rtl)
        self.checked_fields.update(n for n, _ in layout.OUT_FLAT)
        self.compared += 1
        if diffs:
            self.mismatch = Mismatch(chip.cycle, diffs, ins)
            return
        self.rtl.clock()


# ---------------------------------------------------------------------------
# Installing the hook
# ---------------------------------------------------------------------------

_live: list = []  # strong refs: a test's chips are checked after it returns
_level = "g1"
_orig_init = iss2.Chip.__init__
_orig_step = iss2.Chip.step
_installed = False


def _init(self, *a, **kw):
    _orig_init(self, *a, **kw)
    if _level == "g3":
        from .shadow3 import Shadow3

        self._shadow = Shadow3()
    elif _level == "g2":
        from .shadow2 import Shadow2

        self._shadow = Shadow2()
    else:
        self._shadow = Shadow()
    _live.append(self)


def _step(self, pad_in):
    sh: Optional[Shadow] = getattr(self, "_shadow", None)
    if sh is not None and len(pad_in) == N_PINS:
        sh.check(self, [p & 1 for p in pad_in])
    r = _orig_step(self, pad_in)
    if sh is not None and hasattr(sh, "after_step"):
        sh.after_step(self)
    return r


def install(level: str = "g1") -> None:
    """Hook every iss2.Chip; level g1 = lanes only (layout.py), g2 = cluster (layout2.py)."""
    global _installed, _level
    _level = level
    if not _installed:
        iss2.Chip.__init__ = _init
        iss2.Chip.step = _step
        _installed = True


def uninstall() -> None:
    global _installed
    if _installed:
        iss2.Chip.__init__ = _orig_init
        iss2.Chip.step = _orig_step
        _installed = False


def finish_all() -> list[tuple["iss2.Chip", Shadow]]:
    """Final compare of the state after each live chip's last step; returns
    every (chip, shadow) seen since the last call and forgets them."""
    res = []
    for chip in list(_live):
        sh = chip._shadow
        if hasattr(sh, "final"):
            sh.final(chip)
        elif sh.mismatch is None and sh.compared:
            ins = iss_inputs(chip, [1] * N_PINS)
            sh.rtl.set_inputs(ins)
            diffs = compare_fields(iss_outputs(chip), sh.rtl.outputs())
            if diffs:
                sh.mismatch = Mismatch(chip.cycle, diffs, ins)
        res.append((chip, sh))
    _live.clear()
    return res
