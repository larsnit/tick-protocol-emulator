"""ISS-master shadow lockstep for the gate-3 SoC (cluster + configuration
storage + host FIFOs): VER-04 with FIFO contents and the configuration map.

Per step, as in shadow2.py, plus:

* the ISS host operations queued for the step (host_push / host_pull /
  host_cfg_write / host_imem_* / host_dmem_*) drive the RTL host-operation
  port in the same cycle (at most one CFG, one IMEM and one DMEM operation per
  cycle, as the host link produces them);
* state that the ISS API changes between steps (Chip.enable / run / linkerr /
  soft_reset / dmem, the initial configuration and IMEM image) is found by
  comparing the ISS with a snapshot taken right after the previous step, and
  only that difference is copied into the RTL through the backdoor. Every
  other difference is a mismatch;
* compared every cycle: both configuration blocks, ENABLE, CTRL, LINKERR, the
  read port at an address swept over the map, all FIFO contents and counts,
  the chip status outputs, and host IMEM/DMEM read data.
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
from typing import Any, Optional

from tick import iss2
from tick.cfg2 import CFG_BYTES, THREAD0_BASE, THREAD1_BASE

from . import layout3 as L
from .build import build
from .shadow import N_PINS, Mismatch
from .shadow2 import compare_fields as g2_compare, iss_outputs as g2_outputs

FIFO_FIELDS = ("h2t_mem", "t2h_mem", "h2t_rd", "t2h_rd")
G2_NAMES = {n for n, _ in L._expand(L.G2_OUT)}


class _Lib3:
    _lib = None

    @classmethod
    def get(cls):
        if cls._lib is None:
            lib = ctypes.CDLL(str(build(level="g3")))
            lib.tk2_new.restype = ctypes.c_void_p
            for fn in ("tk2_free", "tk2_clock", "tk2_fifo_clear_all"):
                getattr(lib, fn).argtypes = [ctypes.c_void_p]
            lib.tk2_set.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.tk2_get.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.tk2_corrupt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            lib.tk2_imem_write.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
            lib.tk2_dmem_write.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
            lib.tk2_dmem_read_all.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.tk2_fifo_load.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                          ctypes.POINTER(ctypes.c_uint16)]
            lib.tk2_cfg_poke.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
            assert lib.tk2_in_bits() == L.IN_W and lib.tk2_out_bits() == L.OUT_W
            cls._lib = lib
        return cls._lib


class RtlSoc:
    def __init__(self) -> None:
        self.lib = _Lib3.get()
        self.h = self.lib.tk2_new()
        self._in_n = (L.IN_W + 7) // 8
        self._out = ctypes.create_string_buffer((L.OUT_W + 7) // 8)
        self._dm = ctypes.create_string_buffer(64)

    def __del__(self) -> None:
        if getattr(self, "h", None):
            self.lib.tk2_free(self.h)
            self.h = None

    def set_inputs(self, values: dict[str, int]) -> None:
        self.lib.tk2_set(self.h, L.pack(L.IN_FLAT, values).to_bytes(self._in_n, "little"))

    def outputs(self) -> dict[str, int]:
        self.lib.tk2_get(self.h, self._out)
        return L.unpack(L.OUT_FLAT, int.from_bytes(self._out.raw, "little"))

    def clock(self) -> None:
        self.lib.tk2_clock(self.h)

    def dmem(self) -> bytes:
        self.lib.tk2_dmem_read_all(self.h, self._dm)
        return self._dm.raw

    def corrupt(self, field_name: str, cycle: int) -> None:
        pos = 0
        for name, w in L.OUT_FLAT:
            if name == field_name:
                self.lib.tk2_corrupt(self.h, pos, cycle)
                return
            pos += w
        raise KeyError(field_name)


def _snapshot(chip: "iss2.Chip") -> dict[str, Any]:
    return {
        "cfg": bytes(chip._cfg.to_bytes()),
        "enable": list(chip._enable_w),
        "run": chip._run,
        "ctrl": chip._cfg.ctrl,
        "linkerr": chip.linkerr,
        "dmem": bytes(chip._dmem.data),
        "imem": list(chip._imem.words),
        "fifo": [_fifo_words(chip, i) for i in range(4)],
    }


def _fifo_words(chip: "iss2.Chip", i: int) -> list[int]:
    """FIFO i (0 h2t0, 1 h2t1, 2 t2h0, 3 t2h1) as RTL entry words."""
    if i < 2:
        return [(int(c) << 9) | (int(l) << 8) | b for b, l, c in chip.fifos.h2t[i].entries]
    return [(tag << 8) | d for tag, d in chip.fifos.t2h[i - 2].entries]


def _ops_to_inputs(chip: "iss2.Chip", pad_in: list[int]) -> tuple[dict[str, int], dict]:
    v = {n: 0 for n, _ in L.IN_FLAT}
    v["pad_in"] = sum((p & 1) << i for i, p in enumerate(pad_in))
    v["hop_cfg_raddr"] = chip.cycle % CFG_BYTES
    reads: dict = {}
    seen = set()
    for op in chip._host_ops:
        kind = op[0]
        if kind == "push":
            _, t, byte, last, cmd = op
            v[f"hop_push_t{t}"] = 1
            v[f"hop_push_byte_t{t}"] = byte
            v[f"hop_push_last_t{t}"] = int(last)
            v[f"hop_push_cmd_t{t}"] = int(cmd)
            continue
        if kind == "pull":
            v[f"hop_pull_t{op[1]}"] = 1
            continue
        group = kind.split("_")[0]
        assert group not in seen, f"two host {group} operations in one cycle"
        seen.add(group)
        if kind == "cfg_w":
            v["hop_cfg_we"], v["hop_cfg_addr"], v["hop_cfg_wdata"] = 1, op[1], op[2]
        elif kind == "imem_w":
            v["hop_imem_we"], v["hop_imem_addr"], v["hop_imem_wdata"] = 1, op[1], op[2]
        elif kind == "imem_r":
            v["hop_imem_re"], v["hop_imem_addr"] = 1, op[1]
            reads["imem"] = op[1]
        elif kind == "dmem_w":
            v["hop_dmem_we"], v["hop_dmem_addr"], v["hop_dmem_wdata"] = 1, op[1], op[2]
        elif kind == "dmem_r":
            v["hop_dmem_re"], v["hop_dmem_addr"] = 1, op[1]
            reads["dmem"] = op[1]
    return v, reads


def _fifo_list(mem: int, rd: int, count: int) -> list[int]:
    ent = [(mem >> (10 * i)) & 0x3FF for i in range(8)]
    return [ent[(rd + i) % 8] for i in range(count)]


def iss_extra(chip: "iss2.Chip", cfg_raddr: Optional[int] = None) -> dict[str, int]:
    raw = chip._cfg.to_bytes()
    v: dict[str, int] = {}
    for t, base in ((0, THREAD0_BASE), (1, THREAD1_BASE)):
        v[f"cfg_t{t}"] = int.from_bytes(bytes(raw[base:base + 32]), "little")
        v[f"enable_w_t{t}"] = int(bool(chip._enable_w[t]))
        v[f"h2t_count_t{t}"] = chip.fifos.h2t[t].count_r
        v[f"t2h_count_t{t}"] = chip.fifos.t2h[t].count_r
    v["ctrl"] = (chip._cfg.ctrl & 0x3C) | int(chip._run)
    v["linkerr"] = chip.linkerr & 0xF
    v["cfg_rdata"] = chip.host_cfg_read(chip.cycle % CFG_BYTES if cfg_raddr is None else cfg_raddr)
    st = chip.uo_status()
    v["st_run"], v["st_err"], v["st_irq"] = st["run"], st["err"], st["irq"]
    for t in range(2):
        v[f"st_miss_t{t}"] = st[f"miss{t}"]
        v[f"st_tick_t{t}"] = st[f"tick{t}"]
    return v


@dataclass
class Shadow3:
    rtl: RtlSoc = field(default_factory=RtlSoc)
    mismatch: Optional[Mismatch] = None
    compared: int = 0
    pc_armed: list = field(default_factory=lambda: [False, False])
    post: Optional[dict] = None
    pending_imem_read: Optional[int] = None
    syncs: int = 0

    # -- direct ISS API changes between steps ------------------------------
    def _sync(self, chip: "iss2.Chip") -> None:
        now = _snapshot(chip)
        old = self.post
        lib, h = self.rtl.lib, self.rtl.h
        if old is None or now["cfg"] != old["cfg"]:
            for t, base in ((0, THREAD0_BASE), (1, THREAD1_BASE)):
                for off in range(32):
                    a = base + off
                    if old is None or now["cfg"][a] != old["cfg"][a]:
                        lib.tk2_cfg_poke(h, t, off, now["cfg"][a])
            self.syncs += 1
        if old is None or now["enable"] != old["enable"]:
            lib.tk2_cfg_poke(h, 2, 0, int(now["enable"][0]) | (int(now["enable"][1]) << 1))
        if old is None or now["run"] != old["run"] or now["ctrl"] != old["ctrl"]:
            lib.tk2_cfg_poke(h, 3, 0, (now["ctrl"] & 0x3C) | int(now["run"]))
        if old is None or now["linkerr"] != old["linkerr"]:
            lib.tk2_cfg_poke(h, 4, 0, now["linkerr"])
        if old is None or now["imem"] != old["imem"]:
            for a, w in enumerate(now["imem"][:128]):
                if old is None or old["imem"][a] != w:
                    lib.tk2_imem_write(h, a, w & 0xFFFF)
        if old is None or now["dmem"] != old["dmem"]:
            for a in range(64):
                if old is None or old["dmem"][a] != now["dmem"][a]:
                    lib.tk2_dmem_write(h, a, now["dmem"][a])
        for i in range(4):
            if (old is None and now["fifo"][i]) or (old is not None and now["fifo"][i] != old["fifo"][i]):
                w = now["fifo"][i]
                lib.tk2_fifo_load(h, i, len(w), (ctypes.c_uint16 * 8)(*w))
                # A test that appends entries directly may leave the ISS's
                # registered status stale; the RTL has one count register, so
                # make the ISS status agree with its entries.
                bank = (chip.fifos.h2t + chip.fifos.t2h)[i]
                n = len(bank.entries)
                bank.count_r, bank.empty_r, bank.full_r = n, n == 0, n >= 8

    def after_step(self, chip: "iss2.Chip") -> None:
        self.post = _snapshot(chip)

    def _compare(self, chip, ins, reads) -> list:
        rtl = self.rtl.outputs()
        for t in range(2):
            if chip.core.enable_r[t]:
                self.pc_armed[t] = True
        iss = g2_outputs(chip)
        iss.update(iss_extra(chip, ins.get("hop_cfg_raddr")))
        diffs = []
        # gate 2 fields
        diffs += g2_compare(iss, rtl, self.pc_armed)
        # gate 3 fields
        for name, _w in L.OUT_FLAT:
            if name in G2_NAMES or name.split("_t")[0] in FIFO_FIELDS:
                continue
            if name in ("dmem_rdata", "imem_rdata_q"):
                continue
            if iss.get(name) != rtl[name]:
                diffs.append((name, iss.get(name), rtl[name]))
        for t in range(2):
            for kind, bank in (("h2t", chip.fifos.h2t[t]), ("t2h", chip.fifos.t2h[t])):
                want = _fifo_words(chip, t + (0 if kind == "h2t" else 2))
                got = _fifo_list(rtl[f"{kind}_mem_t{t}"], rtl[f"{kind}_rd_t{t}"],
                                 rtl[f"{kind}_count_t{t}"])
                if want != got:
                    diffs.append((f"{kind}_fifo_t{t}", want, got))
        busy = any(chip._enable_w) or any(chip.core.enable_r)
        if "dmem" in reads and not busy and rtl["dmem_rdata"] != chip._dmem.data[reads["dmem"]]:
            diffs.append(("dmem_rdata", chip._dmem.data[reads["dmem"]], rtl["dmem_rdata"]))
        if self.pending_imem_read is not None and rtl["imem_rdata_q"] != self.pending_imem_read:
            diffs.append(("imem_rdata_q", self.pending_imem_read, rtl["imem_rdata_q"]))
        self.pending_imem_read = None
        if "imem" in reads and not busy:
            self.pending_imem_read = chip._imem.words[reads["imem"]]
        dm_rtl = self.rtl.dmem()
        dm_iss = bytes(chip._dmem.data)
        if dm_rtl != dm_iss:
            diffs += [(f"dmem[{a}]", dm_iss[a], dm_rtl[a]) for a in range(64) if dm_iss[a] != dm_rtl[a]]
        return diffs

    def check(self, chip: "iss2.Chip", pad_in: list[int]) -> None:
        if self.mismatch is not None:
            return
        self._sync(chip)
        ins, reads = _ops_to_inputs(chip, pad_in)
        self.rtl.set_inputs(ins)
        diffs = self._compare(chip, ins, reads)
        self.compared += 1
        if diffs:
            self.mismatch = Mismatch(chip.cycle, diffs, ins)
            return
        self.rtl.clock()

    def final(self, chip: "iss2.Chip") -> None:
        if self.mismatch is None and self.compared:
            self._sync(chip)
            ins, reads = _ops_to_inputs(chip, [1] * N_PINS)
            ins.update({k: 0 for k in ins if k.startswith("hop_")})
            ins["hop_cfg_raddr"] = chip.cycle % CFG_BYTES
            self.rtl.set_inputs(ins)
            diffs = self._compare(chip, ins, {})
            if diffs:
                self.mismatch = Mismatch(chip.cycle, diffs, ins)
