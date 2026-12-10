"""Tick v2 ISS skeleton: next-state/commit blocks (ISS-01). Lane filled in G0-3."""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Optional

from .assembler import Image
from .cfg2 import LINKERR_OVERFLOW, Cfg2
from .isa import (
    DMEM_BYTES,
    HOST_FIFO_DEPTH,
    ID_V2,
    IMEM_WORDS,
    N_LOGICAL_PINS,
    N_THREADS,
    AluFn,
    AluiFn,
    ErrBit,
    JmpCond,
    Op,
    PinMode,
    Spr,
    decode,
)

N_PINS = 8


# ---------------------------------------------------------------------------
# Requests / shared types
# ---------------------------------------------------------------------------


@dataclass
class LaneReq:
    kind: str
    mask: int = 0
    val: int = 0
    oe: bool = False
    lp: int = 0
    timed: bool = False
    wait_mask: int = 0
    wait_tc: int = 0
    wait_q: bool = False
    rs: int = 0
    n: int = 0
    mode: int = 0
    data: int = 0


@dataclass
class ThreadState:
    pc: int = 0
    regs: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    z: bool = False
    c: bool = False
    last: bool = False
    cmd: bool = False
    evf: int = 0
    waiting: bool = False
    wait_reason: str = ""  # fifo_pull | fifo_push | mfs_rx | lane
    miss: bool = False
    under: bool = False
    overrun: bool = False
    arb: bool = False
    map_err: bool = False
    cfg_err: bool = False
    ill: bool = False
    sig_pending: bool = False
    result: int = 0
    result_valid: bool = False
    time_latch: int = 0
    time: int = 0


@dataclass
class CoreState:
    threads: list[ThreadState] = field(
        default_factory=lambda: [ThreadState() for _ in range(N_THREADS)]
    )
    # Registered ENABLE (CORE-12 / ISS-07): X in cycle c uses enable_r from c−1.
    enable_r: list[bool] = field(default_factory=lambda: [False, False])
    parity: int = 0
    issued: list[Optional[LaneReq]] = field(default_factory=lambda: [None, None])
    dmem_store: Optional[tuple[int, int]] = None
    fifo_pull: Optional[int] = None
    fifo_push: Optional[tuple[int, int, int]] = None
    # Which thread executed X this cycle (None = empty slot).
    x_thread: Optional[int] = None


@dataclass
class LaneState:
    credit: int = 3
    accepting: Optional[LaneReq] = None
    lp_drive: list[int] = field(default_factory=lambda: [1] * N_LOGICAL_PINS)
    lp_oe: list[int] = field(default_factory=lambda: [0] * N_LOGICAL_PINS)
    complete: bool = False
    # Rising enable seen this cycle (for idle drive / cancel).
    enable_rise: bool = False


@dataclass
class PinState:
    sync: list[list[int]] = field(
        default_factory=lambda: [[1, 1] for _ in range(N_PINS)]
    )
    filt: list[list[int]] = field(
        default_factory=lambda: [[1, 1, 1] for _ in range(N_PINS)]
    )
    # Registered drive into the sync path only (PIN-03 / CON-06): one cycle
    # behind the combinatorial pad (ISS-07). Not used for chip.pad_out.
    sample_out: list[int] = field(default_factory=lambda: [0] * N_PINS)
    sample_oe: list[int] = field(default_factory=lambda: [0] * N_PINS)
    # Registered external pad_in into the sync path (CON-05: visible M+2).
    ext_r: list[int] = field(default_factory=lambda: [1] * N_PINS)
    # Losers of PIN-05 conflicts this cycle (visible to core next cycle).
    map_losers: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class FifoBank:
    entries: deque = field(default_factory=deque)
    count_r: int = 0
    empty_r: bool = True
    full_r: bool = False


@dataclass
class FifosState:
    h2t: list[FifoBank] = field(default_factory=lambda: [FifoBank() for _ in range(N_THREADS)])
    t2h: list[FifoBank] = field(default_factory=lambda: [FifoBank() for _ in range(N_THREADS)])


@dataclass
class ChipView:
    core: CoreState
    lanes: list[LaneState]
    pins: PinState
    fifos: FifosState
    imem: list[int]
    dmem: bytearray
    cfg: Cfg2
    run: bool
    cycle: int
    pad_in: list[int]
    # Host-written ENABLE for this cycle (commits into enable_r at end).
    enable_w: list[bool]


# ---------------------------------------------------------------------------
# Blocks
# ---------------------------------------------------------------------------


class Imem:
    def __init__(self, words: list[int]):
        self.words = list(words) + [0] * max(0, IMEM_WORDS - len(words))
        if len(self.words) > IMEM_WORDS:
            self.words = self.words[:IMEM_WORDS]


class Dmem:
    def __init__(self):
        self.data = bytearray(DMEM_BYTES)


class Lane:
    """Lane stub (G0-3 replaces). Untimed SET only; credit = 3."""

    def __init__(self, tid: int):
        self.tid = tid

    def compute(self, cur: ChipView) -> LaneState:
        st = deepcopy(cur.lanes[self.tid])
        st.accepting = None
        st.complete = False
        st.enable_rise = False
        th_cfg = cur.cfg.threads[self.tid]
        en_r = cur.core.enable_r[self.tid]
        en_w = cur.enable_w[self.tid]

        if en_w and not en_r:
            # CORE-12: lane reset + idle drive on enable rising (commits this cycle).
            st.enable_rise = True
            st.credit = 3
            st.accepting = None
            for lp in range(N_LOGICAL_PINS):
                mode = th_cfg.pinmode[lp]
                idle = th_cfg.pinidle[lp] & 1
                if mode == int(PinMode.PUSHPULL):
                    st.lp_drive[lp] = idle
                    st.lp_oe[lp] = 1
                elif mode == int(PinMode.OPENDRAIN):
                    st.lp_drive[lp] = idle
                    st.lp_oe[lp] = 0 if idle else 1
                else:
                    st.lp_oe[lp] = 0
            return st

        if not en_r or not cur.run:
            # PIN-06: disabled / RUN=0 → OE off (drive state retained).
            st.lp_oe = [0] * N_LOGICAL_PINS
            return st

        req = cur.core.issued[self.tid]
        if req is None:
            st.credit = 3
            return st

        if req.kind == "set" and not req.timed:
            st.accepting = req
            for i in range(N_LOGICAL_PINS):
                if not (req.mask & (1 << i)):
                    continue
                mode = th_cfg.pinmode[i]
                # PIN-04: INPUT-mode logical pins never drive.
                if mode == int(PinMode.INPUT):
                    continue
                bit = 1 if (req.val & (1 << i)) else 0
                if req.oe:
                    st.lp_oe[i] = bit
                else:
                    st.lp_drive[i] = bit
                    st.lp_oe[i] = 1
            st.credit = 3
            return st

        raise NotImplementedError(f"Lane stub: unsupported request {req.kind!r} timed={req.timed}")


class PinUnit:
    @staticmethod
    def resolve(
        *,
        run: bool,
        enable_r: list[bool],
        lanes: list[LaneState],
        cfg: Cfg2,
    ) -> tuple[list[int], list[int], list[tuple[int, int]]]:
        """Combinational pad from committed lane state (ISS-07 / CON-04)."""
        drivers: list[list[tuple[int, int, int, int]]] = [[] for _ in range(N_PINS)]
        for t in range(N_THREADS):
            if not run or not enable_r[t]:
                continue
            th_cfg = cfg.threads[t]
            lane = lanes[t]
            for lp in range(N_LOGICAL_PINS):
                mode = th_cfg.pinmode[lp]
                if mode == int(PinMode.INPUT):
                    continue
                if not lane.lp_oe[lp]:
                    continue
                phys = th_cfg.pinmap[lp] & 7
                drivers[phys].append((t, lp, lane.lp_drive[lp] & 1, mode))

        out = [0] * N_PINS
        oe = [0] * N_PINS
        losers: list[tuple[int, int]] = []
        for p in range(N_PINS):
            ds = drivers[p]
            if not ds:
                continue
            pp = [d for d in ds if d[3] == int(PinMode.PUSHPULL)]
            od = [d for d in ds if d[3] == int(PinMode.OPENDRAIN)]
            if len(pp) >= 1 and (len(pp) + len(od)) >= 2:
                ranked = sorted(ds, key=lambda x: (x[0], x[1]))
                win = ranked[0]
                out[p] = win[2]
                oe[p] = 1
                for d in ranked[1:]:
                    losers.append((d[0], d[1]))
            elif pp:
                out[p] = pp[0][2]
                oe[p] = 1
            elif od:
                drive0 = any(d[2] == 0 for d in od)
                if drive0:
                    out[p] = 0
                    oe[p] = 1
                else:
                    out[p] = 1
                    oe[p] = 0
            else:
                out[p] = ds[0][2]
                oe[p] = 1

        if not run:
            oe = [0] * N_PINS
        return out, oe, losers

    def compute(self, cur: ChipView) -> PinState:
        out, oe, losers = self.resolve(
            run=cur.run,
            enable_r=cur.core.enable_r,
            lanes=cur.lanes,
            cfg=cur.cfg,
        )
        nxt = PinState(
            sync=deepcopy(cur.pins.sync),
            filt=deepcopy(cur.pins.filt),
            sample_out=list(out),
            sample_oe=list(oe),
            ext_r=list(cur.pad_in),
            map_losers=losers,
        )
        # PIN-01/PIN-03: sync samples registered prior pad / ext (CON-05/06).
        # chip.pad_out stays combinatorial on committed lanes (ISS-07).
        for p in range(N_PINS):
            sample = (
                cur.pins.sample_out[p]
                if cur.pins.sample_oe[p]
                else cur.pins.ext_r[p]
            )
            s0, _s1 = cur.pins.sync[p]
            nxt.sync[p] = [sample, s0]
            synced_next = s0
            h0, h1, _h2 = cur.pins.filt[p]
            nxt.filt[p] = [synced_next, h0, h1]
        return nxt

    @staticmethod
    def visible_phys(cur: ChipView, phys: int, filtered: bool) -> int:
        if filtered:
            a, b, c = cur.pins.filt[phys]
            return 1 if (a + b + c) >= 2 else 0
        return cur.pins.sync[phys][1]


class Fifos:
    def compute(self, cur: ChipView, core_nxt: CoreState, host_ops: list[tuple]) -> FifosState:
        # EXCEPTION FIFO-02: core pop/push strobe acts in the same cycle as its X
        nxt = FifosState(
            h2t=[FifoBank() for _ in range(N_THREADS)],
            t2h=[FifoBank() for _ in range(N_THREADS)],
        )
        for t in range(N_THREADS):
            nxt.h2t[t].entries = deque(cur.fifos.h2t[t].entries)
            nxt.t2h[t].entries = deque(cur.fifos.t2h[t].entries)

        overflow = False
        for t in range(N_THREADS):
            core_pop = core_nxt.fifo_pull == t
            core_push = (
                core_nxt.fifo_push
                if core_nxt.fifo_push and core_nxt.fifo_push[0] == t
                else None
            )
            host_push = None
            host_pop = False
            for op in host_ops:
                if op[0] == "push" and op[1] == t:
                    host_push = op
                if op[0] == "pull" and op[1] == t:
                    host_pop = True

            h = nxt.h2t[t].entries
            if host_push and core_pop:
                if h:
                    h.popleft()
                _, _, byte, last, cmd = host_push
                if len(h) < HOST_FIFO_DEPTH:
                    h.append((byte & 0xFF, bool(last), bool(cmd)))
            else:
                if core_pop and h:
                    h.popleft()
                if host_push:
                    _, _, byte, last, cmd = host_push
                    if len(h) < HOST_FIFO_DEPTH:
                        h.append((byte & 0xFF, bool(last), bool(cmd)))
                    else:
                        overflow = True

            q = nxt.t2h[t].entries
            if core_push and host_pop:
                if q:
                    q.popleft()
                _, tag, data = core_push
                if len(q) < HOST_FIFO_DEPTH:
                    q.append((tag & 3, data & 0xFF))
            else:
                if host_pop and q:
                    q.popleft()
                if core_push:
                    _, tag, data = core_push
                    if len(q) < HOST_FIFO_DEPTH:
                        q.append((tag & 3, data & 0xFF))

        for t in range(N_THREADS):
            for bank in (nxt.h2t[t], nxt.t2h[t]):
                n = len(bank.entries)
                bank.count_r = n
                bank.empty_r = n == 0
                bank.full_r = n >= HOST_FIFO_DEPTH
        nxt._overflow = overflow  # type: ignore[attr-defined]
        return nxt


class Core:
    def compute(self, cur: ChipView) -> CoreState:
        nxt = deepcopy(cur.core)
        nxt.issued = [None, None]
        nxt.dmem_store = None
        nxt.fifo_pull = None
        nxt.fifo_push = None
        nxt.x_thread = None

        # ERR.MAP from committed pin conflicts (previous cycle's resolution).
        for t, _lp in cur.pins.map_losers:
            nxt.threads[t].map_err = True

        # CORE-12: enable rising → reset architectural state (commits this cycle).
        for t in range(N_THREADS):
            if cur.enable_w[t] and not cur.core.enable_r[t]:
                self._reset_thread(nxt.threads[t], cur.cfg.threads[t].start_pc)
        nxt.enable_r = [bool(cur.enable_w[0]), bool(cur.enable_w[1])]

        slot = cur.core.parity
        nxt.parity = 1 - cur.core.parity

        if not cur.run:
            return nxt

        # X only if ENABLE was already 1 in the previous cycle (registered).
        if not cur.core.enable_r[slot]:
            return nxt

        th = nxt.threads[slot]
        if th.waiting:
            self._try_wake(cur, nxt, slot)
            if nxt.threads[slot].waiting:
                return nxt
            th = nxt.threads[slot]

        nxt.x_thread = slot
        self._execute(cur, nxt, slot)
        return nxt

    @staticmethod
    def _reset_thread(th: ThreadState, start_pc: int) -> None:
        th.pc = start_pc & 0x7F
        th.regs = [0, 0, 0, 0]
        th.z = th.c = th.last = th.cmd = False
        th.evf = 0
        th.waiting = False
        th.wait_reason = ""
        th.miss = th.under = th.overrun = th.arb = False
        th.map_err = th.cfg_err = th.ill = False
        th.sig_pending = False
        th.result_valid = False
        th.result = 0

    def _try_wake(self, cur: ChipView, nxt: CoreState, t: int) -> None:
        th = nxt.threads[t]
        if not th.waiting:
            return
        if th.wait_reason == "fifo_pull":
            if not cur.fifos.h2t[t].empty_r:
                th.waiting = False
                th.wait_reason = ""
        elif th.wait_reason == "fifo_push":
            if not cur.fifos.t2h[t].full_r:
                th.waiting = False
                th.wait_reason = ""
        elif th.wait_reason == "mfs_rx":
            if th.result_valid:
                th.waiting = False
                th.wait_reason = ""
        elif th.wait_reason == "lane":
            if cur.lanes[t].complete:
                th.waiting = False
                th.wait_reason = ""

    def _execute(self, cur: ChipView, nxt: CoreState, t: int) -> None:
        th = nxt.threads[t]
        word = cur.imem[th.pc & (IMEM_WORDS - 1)]
        d = decode(word)
        op = d["op"]
        next_pc = (th.pc + 1) & 0x7F

        if d.get("reserved") or not isinstance(op, Op):
            th.ill = True
            th.pc = next_pc
            return

        if op == Op.SET:
            if d["timed"] and cur.lanes[t].credit < 1:
                # CORE-06: stall — no side effects; re-execute next slot (X occupied).
                return
            if d["timed"]:
                raise NotImplementedError("timed SET needs real lane")
            nxt.issued[t] = LaneReq(
                kind="set",
                mask=d["mask"],
                val=d["val"],
                oe=d["oe"],
                timed=False,
            )
            th.pc = next_pc
            return

        if op == Op.IN:
            if d["timed"]:
                raise NotImplementedError("IN.T needs real lane")
            th.c = bool(self._logical_in(cur, t, d["lp"]))
            th.z = not th.c
            th.pc = next_pc
            return

        if op == Op.WAIT:
            raise NotImplementedError("WAIT needs real lane")

        if op == Op.JMP:
            if self._eval_cond(th, d["cond"], cur, t):
                th.pc = d["addr"] & 0x7F
            else:
                th.pc = next_pc
            return

        if op == Op.LDI:
            th.regs[d["rd"]] = d["imm"] & 0xFF
            th.z = th.regs[d["rd"]] == 0
            th.pc = next_pc
            return

        if op == Op.ALU:
            self._alu(th, d["fn"], d["rd"], d["rs"])
            th.pc = next_pc
            return

        if op == Op.ALUI:
            self._alui(th, d["fn"], d["rd"], d["imm"])
            th.pc = next_pc
            return

        if op == Op.XFER:
            raise NotImplementedError("XFER needs real lane")

        if op == Op.PULL:
            if cur.fifos.h2t[t].empty_r:
                if d["nb"]:
                    th.under = True
                    th.regs[d["rd"]] = cur.cfg.threads[t].default_byte & 0xFF
                    th.z = th.regs[d["rd"]] == 0
                    th.pc = next_pc
                else:
                    th.waiting = True
                    th.wait_reason = "fifo_pull"
                return
            byte, last, cmd = cur.fifos.h2t[t].entries[0]
            th.regs[d["rd"]] = byte
            th.last = last
            th.cmd = cmd
            th.z = byte == 0
            nxt.fifo_pull = t
            th.pc = next_pc
            return

        if op == Op.PUSH:
            if cur.fifos.t2h[t].full_r:
                th.waiting = True
                th.wait_reason = "fifo_push"
                return
            nxt.fifo_push = (t, d["tag"], th.regs[d["rs"]])
            th.pc = next_pc
            return

        if op == Op.MFS:
            spr = d["spr"]
            if spr == Spr.RX:
                if not th.result_valid:
                    th.waiting = True
                    th.wait_reason = "mfs_rx"
                    return
                th.regs[d["rd"]] = th.result & 0xFF
                th.c = bool((th.result >> 8) & 1)
                th.z = th.regs[d["rd"]] == 0
                th.result_valid = False
            elif spr == Spr.RXH:
                raise NotImplementedError("MFS RXH G0-3")
            elif spr == Spr.PC:
                th.regs[d["rd"]] = th.pc & 0x7F
                th.z = th.regs[d["rd"]] == 0
            elif spr == Spr.SIG:
                th.regs[d["rd"]] = 0
                th.z = True
            elif spr == Spr.ERR:
                th.regs[d["rd"]] = self._err_byte(th)
                th.z = th.regs[d["rd"]] == 0
            elif spr == Spr.EVF:
                th.regs[d["rd"]] = th.evf & 0x1F
                th.z = th.regs[d["rd"]] == 0
            elif spr == Spr.ID:
                th.regs[d["rd"]] = ID_V2
                th.z = False
            elif spr in (Spr.TIME_L, Spr.TIME_H, Spr.PER_L, Spr.PER_M, Spr.PER_H, Spr.PHASE_L, Spr.PHASE_H, Spr.ECFG):
                raise NotImplementedError(f"MFS {Spr(spr).name} G0-3")
            elif spr == Spr.EVCLR:
                th.regs[d["rd"]] = 0
                th.z = True
            else:
                raise NotImplementedError(f"MFS spr={spr}")
            th.pc = next_pc
            return

        if op == Op.MTS:
            spr = d["spr"]
            val = th.regs[d["rs"]] & 0xFF
            if spr == Spr.PC:
                th.pc = val & 0x7F
                return
            if spr == Spr.SIG:
                nxt.threads[1 - t].sig_pending = True
            elif spr == Spr.ERR:
                if val & (1 << ErrBit.MISS):
                    th.miss = False
                if val & (1 << ErrBit.UNDER):
                    th.under = False
                if val & (1 << ErrBit.OVERRUN):
                    th.overrun = False
                if val & (1 << ErrBit.ARB):
                    th.arb = False
                if val & (1 << ErrBit.MAP):
                    th.map_err = False
                if val & (1 << ErrBit.CFG):
                    th.cfg_err = False
                if val & (1 << ErrBit.ILL):
                    th.ill = False
            elif spr in (Spr.PER_L, Spr.PER_M, Spr.PER_H, Spr.PHASE_L, Spr.PHASE_H, Spr.ECFG, Spr.EVCLR):
                raise NotImplementedError(f"MTS {Spr(spr).name} G0-3")
            elif spr in (Spr.RX, Spr.RXH, Spr.TIME_L, Spr.TIME_H, Spr.EVF, Spr.ID):
                pass  # read-only
            else:
                raise NotImplementedError(f"MTS spr={spr}")
            th.pc = next_pc
            return

        if op == Op.LDM:
            addr = (th.regs[d["rb"]] + d["off"]) % DMEM_BYTES
            if d.get("store"):
                nxt.dmem_store = (addr, th.regs[d["reg"]])
            else:
                th.regs[d["reg"]] = cur.dmem[addr]
                th.z = th.regs[d["reg"]] == 0
            th.pc = next_pc
            return

        th.ill = True
        th.pc = next_pc

    def _logical_in(self, cur: ChipView, t: int, lp: int) -> int:
        cfg = cur.cfg.threads[t]
        phys = cfg.pinmap[lp] & 7
        filtered = bool(cfg.glitch & (1 << lp))
        return PinUnit.visible_phys(cur, phys, filtered)

    @staticmethod
    def _err_byte(th: ThreadState) -> int:
        return (
            int(th.miss)
            | (int(th.under) << 1)
            | (int(th.overrun) << 2)
            | (int(th.arb) << 3)
            | (int(th.map_err) << 4)
            | (int(th.cfg_err) << 5)
            | (int(th.ill) << 6)
        )

    def _eval_cond(self, th: ThreadState, cond: int, cur: ChipView, t: int) -> bool:
        if cond == JmpCond.AL:
            return True
        if cond == JmpCond.Z:
            return th.z
        if cond == JmpCond.NZ:
            return not th.z
        if cond == JmpCond.C:
            return th.c
        if cond == JmpCond.NC:
            return not th.c
        if cond == JmpCond.R1DEC:
            was = th.regs[1]
            th.regs[1] = (was - 1) & 0xFF
            th.z = th.regs[1] == 0
            return was != 0
        if JmpCond.E0 <= cond <= JmpCond.E3:
            return bool(th.evf & (1 << (cond - JmpCond.E0)))
        if cond == JmpCond.TK:
            return bool(th.evf & 0x10)
        if cond == JmpCond.LAST:
            return th.last
        if cond == JmpCond.CMD:
            return th.cmd
        if cond == JmpCond.HE:
            return bool(cur.fifos.h2t[t].empty_r)
        if cond == JmpCond.ERR:
            return self._err_byte(th) != 0
        if cond == JmpCond.ARB:
            return th.arb
        raise ValueError(f"unhandled JMP condition {cond}")

    def _alu(self, th: ThreadState, fn: int, rd: int, rs: int) -> None:
        a, b = th.regs[rd], th.regs[rs]
        carry = False
        if fn == AluFn.MOV:
            r = b
        elif fn == AluFn.ADD:
            s = a + b
            r, carry = s & 0xFF, s > 255
        elif fn == AluFn.SUB:
            s = a - b
            r, carry = s & 0xFF, s < 0
        elif fn == AluFn.AND:
            r = a & b
        elif fn == AluFn.OR:
            r = a | b
        elif fn == AluFn.XOR:
            r = a ^ b
        elif fn == AluFn.CMP:
            s = a - b
            th.z = (s & 0xFF) == 0
            th.c = s < 0
            return
        elif fn == AluFn.SHR:
            carry = bool(a & 1)
            r = a >> 1
        else:
            r = a
        th.regs[rd] = r
        th.z = r == 0
        th.c = carry

    def _alui(self, th: ThreadState, fn: int, rd: int, imm: int) -> None:
        a, b = th.regs[rd], imm & 0xFF
        if fn == AluiFn.ADD:
            s = a + b
            th.regs[rd] = s & 0xFF
            th.z = th.regs[rd] == 0
            th.c = s > 255
        elif fn == AluiFn.AND:
            th.regs[rd] = a & b
            th.z = th.regs[rd] == 0
            th.c = False
        elif fn == AluiFn.XOR:
            th.regs[rd] = a ^ b
            th.z = th.regs[rd] == 0
            th.c = False
        elif fn == AluiFn.CMP:
            s = a - b
            th.z = (s & 0xFF) == 0
            th.c = s < 0


# ---------------------------------------------------------------------------
# Chip
# ---------------------------------------------------------------------------


class Chip:
    """v2 ISS top-level. Public API is part of the G0-2 / ISS-07 contract."""

    def __init__(self, image: Image, cfg: Cfg2 | bytes | bytearray):
        if isinstance(cfg, Cfg2):
            self._cfg = cfg
        else:
            self._cfg = Cfg2.from_bytes(cfg)
        self._imem = Imem(image.words)
        self._dmem = Dmem()
        self._core_blk = Core()
        self._lanes_blk = [Lane(0), Lane(1)]
        self._pins_blk = PinUnit()
        self._fifos_blk = Fifos()

        self.core = CoreState()
        self.lanes = [LaneState(), LaneState()]
        self.pins = PinState()
        self.fifos = FifosState()
        self.symbols = dict(image.symbols)

        self._run = False
        self._enable_w = [False, False]
        self.linkerr = 0
        self.cycle = 0
        self.trace: list[dict[str, Any]] = []
        self._host_ops: list[tuple] = []

        for t in range(N_THREADS):
            self.core.threads[t].pc = self._cfg.threads[t].start_pc & 0x7F

    @property
    def run(self) -> bool:
        return self._run

    @run.setter
    def run(self, v: bool) -> None:
        self._run = bool(v)

    @property
    def enable(self) -> list[bool]:
        return list(self._enable_w)

    @enable.setter
    def enable(self, v: list[bool]) -> None:
        self._enable_w = [bool(v[0]), bool(v[1]) if len(v) > 1 else False]

    @property
    def pad_out(self) -> list[int]:
        out, _oe, _ = PinUnit.resolve(
            run=self._run,
            enable_r=self.core.enable_r,
            lanes=self.lanes,
            cfg=self._cfg,
        )
        return out

    @property
    def pad_oe(self) -> list[int]:
        _out, oe, _ = PinUnit.resolve(
            run=self._run,
            enable_r=self.core.enable_r,
            lanes=self.lanes,
            cfg=self._cfg,
        )
        return oe

    @property
    def dmem(self) -> bytearray:
        if any(self.core.enable_r) or any(self._enable_w):
            raise PermissionError("host DMEM access while a thread is enabled")
        return self._dmem.data

    def visible_lp(self, t: int, lp: int) -> int:
        """Visible logical-pin level for tests (CON-05 / CON-06)."""
        cfg = self._cfg.threads[t]
        phys = cfg.pinmap[lp] & 7
        filtered = bool(cfg.glitch & (1 << lp))
        view = ChipView(
            core=self.core,
            lanes=self.lanes,
            pins=self.pins,
            fifos=self.fifos,
            imem=self._imem.words,
            dmem=self._dmem.data,
            cfg=self._cfg,
            run=self._run,
            cycle=self.cycle,
            pad_in=[1] * N_PINS,
            enable_w=self._enable_w,
        )
        return PinUnit.visible_phys(view, phys, filtered)

    def host_push(self, t: int, byte: int, last: bool = False, cmd: bool = False) -> bool:
        """Queue one host→thread push for the next step (ISS-07: one per FIFO/cycle)."""
        for op in self._host_ops:
            if op[0] == "push" and op[1] == t:
                raise RuntimeError(f"second host_push to thread {t} in the same cycle")
        full = len(self.fifos.h2t[t].entries) >= HOST_FIFO_DEPTH
        self._host_ops.append(("push", t, byte & 0xFF, last, cmd))
        return not full

    def host_pull(self, t: int) -> tuple[int, int] | None:
        """Queue one thread→host pull for the next step; return current head."""
        for op in self._host_ops:
            if op[0] == "pull" and op[1] == t:
                raise RuntimeError(f"second host_pull from thread {t} in the same cycle")
        if not self.fifos.t2h[t].entries:
            self._host_ops.append(("pull", t))
            return None
        tag, data = self.fifos.t2h[t].entries[0]
        self._host_ops.append(("pull", t))
        return (tag, data)

    def soft_reset(self) -> None:
        """FIFO-04: soft reset clears all four FIFOs (and registered status)."""
        for t in range(N_THREADS):
            self.fifos.h2t[t] = FifoBank()
            self.fifos.t2h[t] = FifoBank()
        self._host_ops = []

    def step(self, pad_in: list[int]) -> None:
        if len(pad_in) != N_PINS:
            raise ValueError("pad_in must have 8 entries")
        pad_in = [p & 1 for p in pad_in]

        cur = ChipView(
            core=self.core,
            lanes=self.lanes,
            pins=self.pins,
            fifos=self.fifos,
            imem=self._imem.words,
            dmem=self._dmem.data,
            cfg=self._cfg,
            run=self._run,
            cycle=self.cycle,
            pad_in=pad_in,
            enable_w=list(self._enable_w),
        )

        parity = self.core.parity
        core_nxt = self._core_blk.compute(cur)
        lane_nxt = [self._lanes_blk[t].compute(cur) for t in range(N_THREADS)]
        pin_nxt = self._pins_blk.compute(cur)
        fifo_nxt = self._fifos_blk.compute(cur, core_nxt, self._host_ops)
        if getattr(fifo_nxt, "_overflow", False):
            self.linkerr |= LINKERR_OVERFLOW

        if core_nxt.dmem_store is not None:
            addr, val = core_nxt.dmem_store
            self._dmem.data[addr % DMEM_BYTES] = val & 0xFF

        self.core = core_nxt
        self.lanes = lane_nxt
        self.pins = pin_nxt
        self.fifos = fifo_nxt
        self._host_ops = []

        out, oe, _ = PinUnit.resolve(
            run=self._run,
            enable_r=self.core.enable_r,
            lanes=self.lanes,
            cfg=self._cfg,
        )
        self.trace.append(
            {
                "cycle": self.cycle,
                "pc": [self.core.threads[0].pc, self.core.threads[1].pc],
                "slot": self.core.x_thread,
                "parity": parity,
                "accepted": [ln.accepting for ln in self.lanes],
                "lane_events": [],
                "pad_out": out,
                "pad_oe": oe,
                "enable_r": list(self.core.enable_r),
            }
        )
        self.cycle += 1
