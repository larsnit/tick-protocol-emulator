"""ISS-master shadow lockstep for the gate-2 cluster (core, IMEM, DMEM, lanes,
pin unit): VER-04 at core level.

Same protocol as shadow.py (gate 1): before the ISS computes cycle c, the
inputs of cycle c are applied to the RTL from committed ISS state, every RTL
output is compared with the ISS state at the start of cycle c, and the RTL
takes one clock edge. In addition:

* the IMEM is loaded through a backdoor from the ISS image before the first
  compare, and reloaded if the ISS image ever changes (the host link is gate 3);
* the whole DMEM is compared every cycle. A difference is accepted as a host
  write (and copied into the RTL) only while no thread is enabled in the ISS
  and the previous step stored nothing (host DMEM access rule, decision D3);
  anything else is a mismatch;
* the program counter of a thread is compared from the first cycle its
  ENABLE is registered: before that the ISS shows START_PC (Chip.__init__)
  and the RTL its reset value, and nothing reads either (CORE-12 sets it).
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
from typing import Optional

from tick import iss2
from tick.cfg2 import THREAD0_BASE, THREAD1_BASE, enable_ok

from . import layout2 as L
from .build import build
from .shadow import CONDITIONAL, N_PINS, Mismatch

ISS_THREAD_UNUSED = ("miss", "overrun", "arb", "result_valid")


class _Lib2:
    _lib = None

    @classmethod
    def get(cls):
        if cls._lib is None:
            lib = ctypes.CDLL(str(build(level="g2")))
            lib.tk2_new.restype = ctypes.c_void_p
            for fn in ("tk2_free", "tk2_clock"):
                getattr(lib, fn).argtypes = [ctypes.c_void_p]
            lib.tk2_set.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.tk2_get.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.tk2_corrupt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            lib.tk2_imem_write.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
            lib.tk2_imem_read.argtypes = [ctypes.c_void_p, ctypes.c_int]
            lib.tk2_dmem_write.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
            lib.tk2_dmem_read_all.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            assert lib.tk2_in_bits() == L.IN_W, "layout2.py and the built model disagree"
            assert lib.tk2_out_bits() == L.OUT_W, "layout2.py and the built model disagree"
            cls._lib = lib
        return cls._lib


class RtlCluster:
    def __init__(self) -> None:
        self.lib = _Lib2.get()
        self.h = self.lib.tk2_new()
        self._in_n = (L.IN_W + 7) // 8
        self._out = ctypes.create_string_buffer((L.OUT_W + 7) // 8)
        self._dm = ctypes.create_string_buffer(64)

    def __del__(self) -> None:
        if getattr(self, "h", None):
            self.lib.tk2_free(self.h)
            self.h = None

    def set_inputs(self, values: dict[str, int]) -> None:
        word = L.pack(L.IN_FLAT, values)
        self.lib.tk2_set(self.h, word.to_bytes(self._in_n, "little"))

    def outputs(self) -> dict[str, int]:
        self.lib.tk2_get(self.h, self._out)
        return L.unpack(L.OUT_FLAT, int.from_bytes(self._out.raw, "little"))

    def clock(self) -> None:
        self.lib.tk2_clock(self.h)

    def load_imem(self, words: list[int]) -> None:
        for a in range(128):
            self.lib.tk2_imem_write(self.h, a, words[a] & 0xFFFF if a < len(words) else 0)

    def dmem(self) -> bytes:
        self.lib.tk2_dmem_read_all(self.h, self._dm)
        return self._dm.raw

    def dmem_write(self, addr: int, v: int) -> None:
        self.lib.tk2_dmem_write(self.h, addr, v)

    def corrupt(self, field_name: str, cycle: int) -> None:
        pos = 0
        for name, w in L.OUT_FLAT:
            if name == field_name:
                self.lib.tk2_corrupt(self.h, pos, cycle)
                return
            pos += w
        raise KeyError(field_name)


def iss_inputs(chip: "iss2.Chip", pad_in: list[int]) -> dict[str, int]:
    raw = chip._cfg.to_bytes()
    v: dict[str, int] = {}
    for t, base in ((0, THREAD0_BASE), (1, THREAD1_BASE)):
        v[f"cfg_t{t}"] = int.from_bytes(bytes(raw[base:base + L.CFG_BYTES_PER_THREAD]), "little")
        v[f"enable_w_t{t}"] = int(bool(chip._enable_w[t]))
        h = chip.fifos.h2t[t]
        v[f"h2t_empty_t{t}"] = int(bool(h.empty_r))
        v[f"t2h_full_t{t}"] = int(bool(chip.fifos.t2h[t].full_r))
        byte, last, cmd = h.entries[0] if h.entries else (0, False, False)
        v[f"h2t_byte_t{t}"] = byte & 0xFF
        v[f"h2t_last_t{t}"] = int(bool(last))
        v[f"h2t_cmd_t{t}"] = int(bool(cmd))
    v["run"] = int(bool(chip._run))
    v["pad_in"] = sum((p & 1) << i for i, p in enumerate(pad_in))
    return v


def thread_word(th: "iss2.ThreadState") -> int:
    for name in ISS_THREAD_UNUSED:
        assert not getattr(th, name), f"ISS ThreadState.{name} is set; the RTL has no such bit"
    v = {
        "pc": th.pc & 0x7F,
        "regs": sum((r & 0xFF) << (8 * i) for i, r in enumerate(th.regs)),
        "z": int(th.z), "c": int(th.c), "last": int(th.last), "cmd": int(th.cmd),
        "evf": th.evf & 0x1F,
        "wreason": L.WAIT_REASONS.index(th.wait_reason if th.waiting else ""),
        "lane_in": int(th.waiting and th.wait_reason == "lane" and th.lane_wait == "in"),
        "under": int(th.under), "map_err": int(th.map_err), "cfg_err": int(th.cfg_err),
        "ill": int(th.ill), "time_latch": th.time_latch & 0xFF,
    }
    return L.pack(L.THREAD_FIELDS, v)


def iss_outputs(chip: "iss2.Chip") -> dict[str, int]:
    from .shadow import iss_outputs as g1_outputs

    v = g1_outputs(chip)
    core = chip.core
    for t in range(2):
        v[f"req_t{t}"] = L.pack_req(core.issued[t])
        v[f"sig_t{t}"] = int(bool(core.sig_to[t]))
        v[f"enable_r_t{t}"] = int(bool(core.enable_r[t]))
        v[f"th_t{t}"] = thread_word(core.threads[t])
        v[f"fifo_pop_t{t}"] = int(core.fifo_pull == t)
        v[f"fifo_push_t{t}"] = int(bool(core.fifo_push) and core.fifo_push[0] == t)
    v["parity"] = core.parity
    v["x_valid"] = int(core.x_thread is not None)
    v["x_thread"] = core.x_thread or 0
    _, tag, data = core.fifo_push or (0, 0, 0)
    v["push_tag"], v["push_data"] = tag & 3, data & 0xFF
    ct, spr, val = core.cfg_write or (0, 0, 0)
    v["cfg_we"] = int(core.cfg_write is not None)
    v["cfg_thread"], v["cfg_spr"], v["cfg_wdata"] = ct, spr & 0xF, val & 0xFF
    addr, val = core.dmem_store or (0, 0)
    v["dmem_we"] = int(core.dmem_store is not None)
    v["dmem_addr"], v["dmem_wdata"] = addr % 64, val & 0xFF
    return v


PC_MASK = (1 << 7) - 1


def compare_fields(iss: dict[str, int], rtl: dict[str, int], pc_armed: list[bool]):
    diffs = []
    for name, _w in L.OUT_FLAT:
        a, b = iss[name], rtl[name]
        if name == "pad_out":
            m = iss["pad_oe"] & rtl["pad_oe"]
            a, b = a & m, b & m
        base = name[:-3] if name[-3:-1] == "_t" else name
        cond = CONDITIONAL.get(base)
        if cond is not None and not (iss[cond + name[-3:]] or rtl[cond + name[-3:]]):
            continue
        if base == "th" and not pc_armed[int(name[-1])]:
            a, b = a & ~PC_MASK, b & ~PC_MASK
        if a != b:
            if base == "th":  # name the thread-state fields that differ
                da, db = L.unpack(L.THREAD_FIELDS, a), L.unpack(L.THREAD_FIELDS, b)
                for f, _ in L.THREAD_FIELDS:
                    if da[f] != db[f]:
                        diffs.append((f"{name}.{f}", da[f], db[f]))
            else:
                diffs.append((name, a, b))
    return diffs


@dataclass
class Shadow2:
    rtl: RtlCluster = field(default_factory=RtlCluster)
    mismatch: Optional[Mismatch] = None
    compared: int = 0
    pc_armed: list = field(default_factory=lambda: [False, False])
    imem_copy: Optional[list] = None
    dmem_syncs: int = 0

    def _sync_mem(self, chip: "iss2.Chip") -> Optional[list]:
        words = chip._imem.words
        if self.imem_copy != words:
            self.rtl.load_imem(words)
            self.imem_copy = list(words)
        iss_dm = bytes(chip._dmem.data)
        rtl_dm = self.rtl.dmem()
        if iss_dm == rtl_dm:
            return None
        host_ok = not any(chip.core.enable_r) and chip.core.dmem_store is None
        diffs = [(f"dmem[{a}]", iss_dm[a], rtl_dm[a]) for a in range(64) if iss_dm[a] != rtl_dm[a]]
        if not host_ok:
            return diffs
        for a, x, _ in ((int(n[5:-1]), x, y) for n, x, y in diffs):
            self.rtl.dmem_write(a, x)
        self.dmem_syncs += 1
        return None

    def _compare(self, chip, ins) -> list:
        self.rtl.set_inputs(ins)
        for t in range(2):
            if chip.core.enable_r[t]:
                self.pc_armed[t] = True
        diffs = self._sync_mem(chip) or []
        return diffs + compare_fields(iss_outputs(chip), self.rtl.outputs(), self.pc_armed)

    def check(self, chip: "iss2.Chip", pad_in: list[int]) -> None:
        if self.mismatch is not None:
            return
        ins = iss_inputs(chip, pad_in)
        diffs = self._compare(chip, ins)
        self.compared += 1
        if diffs:
            self.mismatch = Mismatch(chip.cycle, diffs, ins)
            return
        self.rtl.clock()

    def final(self, chip: "iss2.Chip") -> None:
        if self.mismatch is None and self.compared:
            ins = iss_inputs(chip, [1] * N_PINS)
            diffs = self._compare(chip, ins)
            if diffs:
                self.mismatch = Mismatch(chip.cycle, diffs, ins)
