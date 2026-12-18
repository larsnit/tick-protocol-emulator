"""Tick v2 ISS: next-state/commit blocks (ISS-01). Lane lives in lane2.py (G0-3)."""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Optional

from .assembler import Image
from .cfg2 import (
    ADDR_CTRL,
    ADDR_ENABLE,
    ADDR_ID,
    ADDR_LINKERR,
    ADDR_RX_COUNT0,
    ADDR_RX_COUNT1,
    ADDR_TX_FREE0,
    ADDR_TX_FREE1,
    CFG_BYTES,
    CTRL_IRQ_EN_ERR,
    CTRL_IRQ_EN_RX,
    CTRL_RUN,
    CTRL_SOFT_RESET,
    LINKERR_IMEM_REJECTED,
    LINKERR_OVERFLOW,
    THREAD0_BASE,
    THREAD_STRIDE,
    Cfg2,
)
from .cfg2 import enable_ok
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
    WaitTc,
    XferMode,
    decode,
)
from .lane2 import Lane, LaneReq, LaneState, TICK_BIT

N_PINS = 8


# ---------------------------------------------------------------------------
# Requests / shared types
# ---------------------------------------------------------------------------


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
    lane_wait: str = ""  # in | wait: what the lane wake delivers
    miss: bool = False
    under: bool = False
    overrun: bool = False
    arb: bool = False
    map_err: bool = False
    cfg_err: bool = False
    ill: bool = False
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
    # MTS PER/PHASE/ECFG: (thread, spr, value) applied to Cfg2 at commit (CFG-05).
    cfg_write: Optional[tuple[int, int, int]] = None
    # MTS SIG: registered one-cycle pulse into the *other* thread's lane (ISA-01).
    sig_to: list[bool] = field(default_factory=lambda: [False, False])


@dataclass
class PinState:
    sync: list[list[int]] = field(
        default_factory=lambda: [[1, 1] for _ in range(N_PINS)]
    )
    filt: list[list[int]] = field(
        default_factory=lambda: [[1, 1, 1] for _ in range(N_PINS)]
    )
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
                if (th_cfg.oe_gate_mask >> lp) & 1 and not lane.gate_open:
                    continue  # PIN-08: OE AND-ed with the selected level event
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
            map_losers=losers,
        )
        # PIN-01 / PIN-03 / ISS-07: first sync stage samples this cycle's pad
        # level (combinational resolve when OE, else pad_in). Two flops → visible.
        for p in range(N_PINS):
            sample = out[p] if oe[p] else (cur.pad_in[p] & 1)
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
        nxt.sig_to = [False, False]
        nxt.cfg_write = None

        # ERR.MAP from committed pin conflicts (previous cycle's resolution).
        for t, _lp in cur.pins.map_losers:
            nxt.threads[t].map_err = True

        # CORE-12: enable rising → reset architectural state (commits this cycle).
        nxt.enable_r = [bool(cur.enable_w[0]), bool(cur.enable_w[1])]
        for t in range(N_THREADS):
            if cur.enable_w[t] and not cur.core.enable_r[t]:
                if enable_ok(cur.cfg.threads[t]):
                    self._reset_thread(nxt.threads[t], cur.cfg.threads[t].start_pc)
                else:
                    # CFG-06 / ENG-09: the enable is rejected, sticky ERR.CFG set.
                    nxt.threads[t].cfg_err = True
                    nxt.enable_r[t] = False

        slot = cur.core.parity
        nxt.parity = 1 - cur.core.parity

        if not cur.run:
            return nxt

        # CORE-08: registered trap request from the thread's own lane. Redirect in
        # the first cycle it is visible (any parity); an X in that cycle is squashed.
        squash = False
        for t in range(N_THREADS):
            ln = cur.lanes[t]
            if ln.trap_req and cur.core.enable_r[t]:
                tt = nxt.threads[t]
                tt.pc = ln.trap_vec & 0x7F
                if ln.trap_ev:
                    tt.evf = ln.evf & 0x1F  # EV-06: EVF reports the winning event
                tt.waiting = False
                tt.wait_reason = ""
                tt.lane_wait = ""
                if t == slot:
                    squash = True
        if squash:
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
        th.lane_wait = ""
        th.miss = th.under = th.overrun = th.arb = False
        th.map_err = th.cfg_err = th.ill = False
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
            if cur.lanes[t].result_valid:
                th.waiting = False
                th.wait_reason = ""
        elif th.wait_reason == "lane":
            ln = cur.lanes[t]
            if ln.wake:  # registered level (CON-07): visible from the first slot after
                if th.lane_wait == "in":
                    th.c = bool(ln.int_bit)
                    th.z = not th.c
                else:
                    th.evf = ln.evf & 0x1F
                th.waiting = False
                th.wait_reason = ""
                th.lane_wait = ""

    def _execute(self, cur: ChipView, nxt: CoreState, t: int) -> None:
        th = nxt.threads[t]
        word = cur.imem[th.pc & (IMEM_WORDS - 1)]
        d = decode(word)
        op = d["op"]
        next_pc = (th.pc + 1) & 0x7F

        if d.get("reserved") or not isinstance(op, Op) or self._illegal(d):
            th.ill = True
            th.pc = next_pc
            return

        if op == Op.SET:
            if d["timed"] and cur.lanes[t].credit < 1:
                # CORE-05/06: stall — no side effects; re-execute next slot (X occupied).
                return
            nxt.issued[t] = LaneReq(
                kind="set",
                mask=d["mask"],
                val=d["val"],
                oe=d["oe"],
                timed=d["timed"],
            )
            th.pc = next_pc
            return

        if op == Op.IN:
            if d["timed"]:
                if cur.lanes[t].credit < 1:
                    return  # CORE-05/06 stall
                nxt.issued[t] = LaneReq(kind="in", lp=d["lp"], timed=True)
                th.pc = next_pc
                th.waiting = True  # CORE-07: sleeps until the lane reports completion
                th.wait_reason = "lane"
                th.lane_wait = "in"
                return
            th.c = bool(self._logical_in(cur, t, d["lp"]))
            th.z = not th.c
            th.pc = next_pc
            return

        if op == Op.WAIT:
            if d["q"]:
                # Q-12: WAIT.Q posts an event-wait queue entry; the thread does not sleep.
                if cur.lanes[t].credit < 1:
                    return  # CORE-05/06 stall
                nxt.issued[t] = LaneReq(
                    kind="waitq", wait_mask=d["evmask"] & 0xF, wait_tc=d["tc"], timed=True
                )
                th.pc = next_pc
                return
            tick_wait = bool(d["evmask"] & TICK_BIT)
            if tick_wait and cur.lanes[t].credit < 1:
                return  # CORE-05/06 stall: a tick-WAIT is a queue entry
            nxt.issued[t] = LaneReq(
                kind="wait",
                wait_mask=d["evmask"],
                wait_tc=d["tc"],
                timed=tick_wait,
            )
            th.pc = next_pc
            th.waiting = True
            th.wait_reason = "lane"
            th.lane_wait = "wait"
            return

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
            if cur.lanes[t].credit < 1:
                return  # CORE-05/06 stall
            data = th.regs[d["rs"]] & 0xFF if d["mode"] != int(XferMode.IN) else 0
            nxt.issued[t] = LaneReq(
                kind="xfer", timed=True, mode=d["mode"], n=d["n"], rs=d["rs"], data=data
            )
            th.pc = next_pc
            return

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
            ln = cur.lanes[t]
            tcfg = cur.cfg.threads[t]
            if spr == Spr.RX:
                if not ln.result_valid:
                    th.waiting = True
                    th.wait_reason = "mfs_rx"
                    return
                th.regs[d["rd"]] = ln.result & 0xFF
                th.c = bool((ln.result >> 8) & 1)
                th.z = th.regs[d["rd"]] == 0
                nxt.issued[t] = LaneReq(kind="rx_take")
            elif spr == Spr.RXH:
                th.regs[d["rd"]] = (ln.result >> 8) & 0xFF
                th.z = th.regs[d["rd"]] == 0
            elif spr == Spr.TIME_L:
                # TMR-08: value at the start of this X cycle; latches TIME_H.
                th.regs[d["rd"]] = ln.time & 0xFF
                th.time_latch = (ln.time >> 8) & 0xFF
                th.z = th.regs[d["rd"]] == 0
            elif spr == Spr.TIME_H:
                th.regs[d["rd"]] = th.time_latch & 0xFF
                th.z = th.regs[d["rd"]] == 0
            elif spr in (Spr.PER_L, Spr.PER_M, Spr.PER_H, Spr.PHASE_L, Spr.PHASE_H, Spr.ECFG):
                th.regs[d["rd"]] = self._cfg_read(tcfg, spr)
                th.z = th.regs[d["rd"]] == 0
            elif spr == Spr.PC:
                th.regs[d["rd"]] = th.pc & 0x7F
                th.z = th.regs[d["rd"]] == 0
            elif spr == Spr.SIG:
                th.regs[d["rd"]] = 0
                th.z = True
            elif spr == Spr.ERR:
                th.regs[d["rd"]] = self._err_byte(th, ln)
                th.z = th.regs[d["rd"]] == 0
            elif spr == Spr.EVF:
                th.regs[d["rd"]] = th.evf & 0x1F
                th.z = th.regs[d["rd"]] == 0
            elif spr == Spr.ID:
                th.regs[d["rd"]] = ID_V2
                th.z = False
            elif spr == Spr.EVCLR:
                th.regs[d["rd"]] = ln.ev_pending & 0xF
                th.z = th.regs[d["rd"]] == 0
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
                nxt.sig_to[1 - t] = True  # ISA-01: SIG pending of the other thread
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
                # Lane-owned sticky bits (MISS, OVERRUN, ARB) clear in the lane.
                nxt.issued[t] = LaneReq(kind="err_clr", mask=val)
            elif spr in (Spr.PER_L, Spr.PER_M, Spr.PER_H, Spr.PHASE_L, Spr.PHASE_H, Spr.ECFG):
                nxt.cfg_write = (t, int(spr), val)  # CFG-05: same storage, applied at commit
            elif spr == Spr.EVCLR:
                nxt.issued[t] = LaneReq(kind="evclr", mask=val)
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

    @staticmethod
    def _illegal(d: dict) -> bool:
        """Encodings of a defined opcode that the assembler never emits (ISA-03,
        open question G2-Q1): executed like a reserved opcode (CORE-13), so
        that no illegal request ever reaches a lane (lane_assume A5)."""
        op = d["op"]
        if op == Op.WAIT:
            tick = bool(d["evmask"] & TICK_BIT)
            if d["q"]:
                return tick  # WAIT.Q with TICK in the mask
            return tick and d["tc"] in (int(WaitTc.REARM), int(WaitTc.IDLE))
        if op == Op.XFER:
            if d["mode"] == 3:
                return True
            return d["mode"] != int(XferMode.IN) and d["n"] > 8
        return False

    def _logical_in(self, cur: ChipView, t: int, lp: int) -> int:
        cfg = cur.cfg.threads[t]
        phys = cfg.pinmap[lp] & 7
        filtered = bool(cfg.glitch & (1 << lp))
        return PinUnit.visible_phys(cur, phys, filtered)

    @staticmethod
    def _cfg_read(tcfg, spr: int) -> int:
        if spr == Spr.PER_L:
            return tcfg.per_fp & 0xFF
        if spr == Spr.PER_M:
            return (tcfg.per_fp >> 8) & 0xFF
        if spr == Spr.PER_H:
            return (tcfg.per_fp >> 16) & 0xF
        if spr == Spr.PHASE_L:
            return tcfg.phase & 0xFF
        if spr == Spr.PHASE_H:
            return (tcfg.phase >> 8) & 0xFF
        # ECFG alias: [0] MSB_FIRST, [1] CLK_EN, [2] CPHA, [3] CPOL
        return (
            int(tcfg.msb_first)
            | (int(tcfg.clk_en) << 1)
            | (int(tcfg.cpha) << 2)
            | (int(tcfg.cpol) << 3)
        )

    @staticmethod
    def apply_cfg_write(cfg: Cfg2, t: int, spr: int, val: int) -> None:
        tc = cfg.threads[t]
        val &= 0xFF
        if spr == Spr.PER_L:
            tc.per_fp = (tc.per_fp & ~0xFF) | val
        elif spr == Spr.PER_M:
            tc.per_fp = (tc.per_fp & ~(0xFF << 8)) | (val << 8)
        elif spr == Spr.PER_H:
            tc.per_fp = (tc.per_fp & ~(0xF << 16)) | ((val & 0xF) << 16)
        elif spr == Spr.PHASE_L:
            tc.phase = (tc.phase & ~0xFF) | val
        elif spr == Spr.PHASE_H:
            tc.phase = (tc.phase & 0xFF) | (val << 8)
        elif spr == Spr.ECFG:
            tc.msb_first = bool(val & 1)
            tc.clk_en = bool(val & 2)
            tc.cpha = bool(val & 4)
            tc.cpol = bool(val & 8)

    @staticmethod
    def _err_byte(th: ThreadState, ln: LaneState) -> int:
        return (
            int(th.miss or ln.miss)
            | (int(th.under) << 1)
            | (int(th.overrun or ln.overrun) << 2)
            | (int(th.arb or ln.arb) << 3)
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
            return self._err_byte(th, cur.lanes[t]) != 0
        if cond == JmpCond.ARB:
            return th.arb or cur.lanes[t].arb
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

    # ------------------------------------------------------------------
    # Host operations (gate 3). The SPI host link turns each transaction into
    # these byte/word operations; each one acts at the commit of the next
    # step, like host_push / host_pull, so its effect is visible from the
    # cycle after. Reads return the committed state at the time of the call.
    # ------------------------------------------------------------------

    def _thread_enabled(self, t: int) -> bool:
        return bool(self._enable_w[t] or self.core.enable_r[t])

    def host_cfg_write(self, addr: int, val: int) -> None:
        """CFG_WRITE of one byte (CFG-02/03/07; CTRL and LINKERR rules of §9a)."""
        self._host_ops.append(("cfg_w", addr & 0xFF, val & 0xFF))

    def host_cfg_read(self, addr: int) -> int:
        """CFG_READ of one byte: storage read-back (CFG-03), status registers,
        reserved bytes read 0 (CFG-07)."""
        addr &= 0xFF
        if addr == ADDR_ENABLE:
            return int(self._enable_w[0]) | (int(self._enable_w[1]) << 1)
        if addr == ADDR_CTRL:
            return (self._cfg.ctrl & ~(CTRL_RUN | CTRL_SOFT_RESET) & 0x3F) | int(self._run)
        if addr == ADDR_TX_FREE0:
            return HOST_FIFO_DEPTH - self.fifos.h2t[0].count_r
        if addr == ADDR_TX_FREE1:
            return HOST_FIFO_DEPTH - self.fifos.h2t[1].count_r
        if addr == ADDR_RX_COUNT0:
            return self.fifos.t2h[0].count_r
        if addr == ADDR_RX_COUNT1:
            return self.fifos.t2h[1].count_r
        if addr == ADDR_LINKERR:
            return self.linkerr & 0xF
        if addr == ADDR_ID:
            return ID_V2
        if addr >= CFG_BYTES or addr < THREAD0_BASE:
            return 0
        off = (addr - THREAD0_BASE) % THREAD_STRIDE
        if off >= 0x1E:
            return 0
        return self._cfg.to_bytes()[addr]

    def host_imem_write(self, waddr: int, word: int) -> None:
        """IMEM_WRITE of one word (IMEM-02: rejected while a thread is enabled)."""
        self._host_ops.append(("imem_w", waddr & (IMEM_WORDS - 1), word & 0xFFFF))

    def host_imem_read(self, waddr: int) -> Optional[int]:
        """IMEM_READ of one word (IMEM-03): None and LINKERR.IMEM_REJECTED while
        a thread is enabled."""
        self._host_ops.append(("imem_r", waddr & (IMEM_WORDS - 1)))
        if self._thread_enabled(0) or self._thread_enabled(1):
            return None
        return self._imem.words[waddr & (IMEM_WORDS - 1)]

    def host_dmem_write(self, addr: int, val: int) -> None:
        """DMEM_WRITE of one byte (D3: rejected while a thread is enabled)."""
        self._host_ops.append(("dmem_w", addr % DMEM_BYTES, val & 0xFF))

    def host_dmem_read(self, addr: int) -> Optional[int]:
        """DMEM_READ of one byte (D3): None and LINKERR while a thread is enabled."""
        self._host_ops.append(("dmem_r", addr % DMEM_BYTES))
        if self._thread_enabled(0) or self._thread_enabled(1):
            return None
        return self._dmem.data[addr % DMEM_BYTES]

    def _apply_host_ops(self, core_nxt: CoreState, fifo_nxt: FifosState, link_set: int) -> None:
        """Commit of this cycle's host operations (after the core, lanes and FIFOs)."""
        w1c = 0
        busy = self._thread_enabled(0) or self._thread_enabled(1)
        for op in self._host_ops:
            kind = op[0]
            if kind == "cfg_w":
                _, addr, val = op
                if addr == ADDR_ENABLE:
                    self._enable_w = [bool(val & 1), bool(val & 2)]
                elif addr == ADDR_CTRL:
                    self._run = bool(val & CTRL_RUN)
                    self._cfg.ctrl = val & (CTRL_IRQ_EN_RX | CTRL_IRQ_EN_ERR | 0x30)
                    if val & CTRL_SOFT_RESET:  # FIFO-04 (self-clearing)
                        for t in range(N_THREADS):
                            fifo_nxt.h2t[t] = FifoBank()
                            fifo_nxt.t2h[t] = FifoBank()
                elif addr == ADDR_LINKERR:
                    w1c |= val
                elif THREAD0_BASE <= addr < CFG_BYTES:
                    t = (addr - THREAD0_BASE) // THREAD_STRIDE
                    if (addr - THREAD0_BASE) % THREAD_STRIDE >= 0x1E:
                        continue  # reserved (CFG-07)
                    if self._thread_enabled(t):
                        core_nxt.threads[t].cfg_err = True  # CFG-02
                    else:
                        self._cfg.write(addr, val)
            elif kind == "link_err":
                link_set |= op[1]
            elif kind in ("imem_w", "imem_r", "dmem_w", "dmem_r"):
                if busy:
                    link_set |= LINKERR_IMEM_REJECTED  # IMEM-02/03, D3 (G3-Q2)
                elif kind == "imem_w":
                    self._imem.words[op[1]] = op[2]
                elif kind == "dmem_w":
                    self._dmem.data[op[1]] = op[2]
        # W1C first, then this cycle's sets: a new error is never lost (HL-05).
        self.linkerr = (self.linkerr & ~w1c & 0xF) | link_set

    def uo_status(self) -> dict[str, int]:
        """Chip-top status outputs (SYS-01): RUN, ERR, IRQ, MISS/TICK per thread."""
        err = any(Core._err_byte(self.core.threads[t], self.lanes[t]) for t in range(N_THREADS))
        rx = [bool(self.fifos.t2h[t].count_r) for t in range(N_THREADS)]
        ctrl = self._cfg.ctrl
        irq_rx = bool(ctrl & CTRL_IRQ_EN_RX) and any(rx)
        irq_rx |= any(bool(ctrl & (0x10 << t)) and rx[t] for t in range(N_THREADS))  # HL-06
        irq = irq_rx or (bool(ctrl & CTRL_IRQ_EN_ERR) and (err or bool(self.linkerr)))
        return {
            "run": int(self._run), "err": int(err), "irq": int(irq),
            "miss0": int(self.lanes[0].miss), "tick0": int(self.lanes[0].tick),
            "miss1": int(self.lanes[1].miss), "tick1": int(self.lanes[1].tick),
        }

    def status_byte(self) -> int:
        """Host-link STATUS byte (docs/isa.md host link v0.2, HL-03), as the chip
        snapshots it on CS_n fall: RUN, IRQ, RX_AVAIL (any thread), TX_FULL (any
        thread, open question G3-Q4), ERR, LINKERR, 0, 1."""
        st = self.uo_status()
        rx = any(self.fifos.t2h[t].count_r for t in range(N_THREADS))
        tx_full = any(self.fifos.h2t[t].full_r for t in range(N_THREADS))
        return ((st["run"] << 7) | (st["irq"] << 6) | (int(rx) << 5) | (int(tx_full) << 4)
                | (st["err"] << 3) | (int(bool(self.linkerr & 0xF)) << 2) | 0x01)

    def host_link_error(self, bits: int) -> None:
        """LINKERR bits the link layer sets itself (BADCMD bit 0, ABORTED bit 3)."""
        self._host_ops.append(("link_err", bits & 0xF))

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
        link_set = LINKERR_OVERFLOW if getattr(fifo_nxt, "_overflow", False) else 0
        self._apply_host_ops(core_nxt, fifo_nxt, link_set)

        if core_nxt.cfg_write is not None:
            Core.apply_cfg_write(self._cfg, *core_nxt.cfg_write)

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
                "lane_events": [list(ln.log) for ln in self.lanes],
                "tick": [ln.tick for ln in self.lanes],
                "pad_out": out,
                "pad_oe": oe,
                "enable_r": list(self.core.enable_r),
            }
        )
        self.cycle += 1
