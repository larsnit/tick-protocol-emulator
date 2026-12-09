"""Tick v2 ISS skeleton: next-state/commit blocks (ISS-01). Lane filled in G0-3."""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Optional

from .assembler import Image
from .cfg2 import Cfg2, ThreadCfg
from .isa import (
    DMEM_BYTES,
    HOST_FIFO_DEPTH,
    IMEM_WORDS,
    L_IN,
    L_IN_FILTERED,
    L_OUT,
    L_OWN,
    N_LOGICAL_PINS,
    N_THREADS,
    AluFn,
    AluiFn,
    ErrBit,
    JmpCond,
    Op,
    PinMode,
    PushTag,
    Spr,
    WaitTc,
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
    enabled: bool = False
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
    enable_holdoff: bool = False  # CORE-12: skip X on enable-registration cycle


@dataclass
class CoreState:
    threads: list[ThreadState] = field(
        default_factory=lambda: [ThreadState() for _ in range(N_THREADS)]
    )
    parity: int = 0
    issued: list[Optional[LaneReq]] = field(default_factory=lambda: [None, None])
    # DMEM write from this X (applied at commit)
    dmem_store: Optional[tuple[int, int]] = None  # (addr, data)
    # FIFO intents from this X
    fifo_pull: Optional[int] = None  # thread
    fifo_push: Optional[tuple[int, int, int]] = None  # (t, tag, data)
    map_err_set: list[bool] = field(default_factory=lambda: [False, False])


@dataclass
class LaneState:
    credit: int = 3
    accepting: Optional[LaneReq] = None
    lp_drive: list[int] = field(default_factory=lambda: [1] * N_LOGICAL_PINS)
    lp_oe: list[int] = field(default_factory=lambda: [0] * N_LOGICAL_PINS)
    complete: bool = False  # wake from lane wait (stub unused)
    reset_token: int = 0


@dataclass
class PinState:
    sync: list[list[int]] = field(
        default_factory=lambda: [[1, 1] for _ in range(N_PINS)]
    )
    filt: list[list[int]] = field(
        default_factory=lambda: [[1, 1, 1] for _ in range(N_PINS)]
    )
    pad_out: list[int] = field(default_factory=lambda: [0] * N_PINS)
    pad_oe: list[int] = field(default_factory=lambda: [0] * N_PINS)
    # phys -> which (thread, lp) won drive this cycle (for MAP); filled by compute
    map_losers: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class FifoBank:
    """One direction FIFO with registered status."""

    entries: deque = field(default_factory=deque)
    # registered status (visible to core next cycle / CON-07)
    count_r: int = 0
    empty_r: bool = True
    full_r: bool = False


@dataclass
class FifosState:
    h2t: list[FifoBank] = field(default_factory=lambda: [FifoBank() for _ in range(N_THREADS)])
    t2h: list[FifoBank] = field(default_factory=lambda: [FifoBank() for _ in range(N_THREADS)])


@dataclass
class ChipView:
    """Committed snapshot readable by every block.compute()."""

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


# ---------------------------------------------------------------------------
# Blocks
# ---------------------------------------------------------------------------


class Imem:
    def __init__(self, words: list[int]):
        self.words = list(words) + [0] * (IMEM_WORDS - len(words))
        if len(self.words) > IMEM_WORDS:
            self.words = self.words[:IMEM_WORDS]

    def read(self, addr: int) -> int:
        return self.words[addr & (IMEM_WORDS - 1)]


class Dmem:
    def __init__(self):
        self.data = bytearray(DMEM_BYTES)

    def compute_apply_store(self, cur: ChipView, nxt_store: Optional[tuple[int, int]]) -> bytearray:
        out = bytearray(cur.dmem)
        if nxt_store is not None:
            addr, val = nxt_store
            out[addr % DMEM_BYTES] = val & 0xFF
        return out


class Lane:
    """Lane stub (G0-3 replaces). Untimed SET only; credit = 3."""

    def __init__(self, tid: int):
        self.tid = tid

    def compute(self, cur: ChipView) -> LaneState:
        st = deepcopy(cur.lanes[self.tid])
        th_cfg = cur.cfg.threads[self.tid]
        th = cur.core.threads[self.tid]
        st.accepting = None
        st.complete = False

        # Enable rising handled via reset_token bump from Chip; apply idle (PIN-07).
        if not th.enabled or not cur.run:
            st.lp_oe = [0] * N_LOGICAL_PINS
            return st

        req = cur.core.issued[self.tid]
        if req is None:
            st.credit = 3
            return st

        if req.kind == "set" and not req.timed:
            st.accepting = req
            for i in range(N_LOGICAL_PINS):
                if req.mask & (1 << i):
                    bit = 1 if (req.val & (1 << i)) else 0
                    if req.oe:
                        st.lp_oe[i] = bit
                    else:
                        mode = th_cfg.pinmode[i]
                        if mode == int(PinMode.INPUT):
                            continue
                        st.lp_drive[i] = bit
                        st.lp_oe[i] = 1
            st.credit = 3
            return st

        raise NotImplementedError(f"Lane stub: unsupported request {req.kind!r} timed={req.timed}")


class PinUnit:
    def compute(self, cur: ChipView) -> PinState:
        nxt = PinState(
            sync=deepcopy(cur.pins.sync),
            filt=deepcopy(cur.pins.filt),
            pad_out=list(cur.pins.pad_out),
            pad_oe=list(cur.pins.pad_oe),
            map_losers=[],
        )
        # Pad register from committed lane drive (accept cycle a → pad at a+L_OUT).
        drivers: list[list[tuple[int, int, int, int]]] = [[] for _ in range(N_PINS)]
        # entries: (thread, lp, drive, mode)
        for t in range(N_THREADS):
            th = cur.core.threads[t]
            cfg = cur.cfg.threads[t]
            lane = cur.lanes[t]
            if not cur.run or not th.enabled:
                continue
            for lp in range(N_LOGICAL_PINS):
                phys = cfg.pinmap[lp] & 7
                mode = cfg.pinmode[lp]
                if lane.lp_oe[lp]:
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
                # PIN-05: lowest (thread, lp) wins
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
                # wired-AND: drive 0 if any drives 0; OE if any drives 0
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

        if not cur.run:
            oe = [0] * N_PINS

        # L_OUT: register pad from resolved drive (action → pad next cycle).
        nxt.pad_out = out
        nxt.pad_oe = oe
        nxt.map_losers = losers

        # PIN-01: sync every cycle; sample pad (driven value if OE — PIN-03).
        for p in range(N_PINS):
            sample = cur.pins.pad_out[p] if cur.pins.pad_oe[p] else (cur.pad_in[p] & 1)
            s0, s1 = cur.pins.sync[p]
            nxt.sync[p] = [sample, s0]
            # filter history shifts from sync output (s0 was previous first stage;
            # visible sync is s1 in committed; shift filt from new s1 path)
            # After this cycle, synced value visible is nxt.sync[p][1] (== old s0).
            synced_next = s0  # value becoming visible this commit
            h0, h1, h2 = cur.pins.filt[p]
            nxt.filt[p] = [synced_next, h0, h1]

        return nxt

    @staticmethod
    def visible_phys(cur: ChipView, phys: int, filtered: bool) -> int:
        """Level visible to consumers this cycle (CON-05 / CON-06 path)."""
        if filtered:
            a, b, c = cur.pins.filt[phys]
            return 1 if (a + b + c) >= 2 else 0
        return cur.pins.sync[phys][1]


class Fifos:
    def compute(self, cur: ChipView, core_nxt: CoreState, host_ops: list[tuple]) -> FifosState:
        nxt = FifosState(
            h2t=[FifoBank(entries=deque(cur.fifos.h2t[t].entries), count_r=0, empty_r=True, full_r=False) for t in range(N_THREADS)],
            t2h=[FifoBank(entries=deque(cur.fifos.t2h[t].entries), count_r=0, empty_r=True, full_r=False) for t in range(N_THREADS)],
        )
        # Copy queues
        for t in range(N_THREADS):
            nxt.h2t[t].entries = deque(cur.fifos.h2t[t].entries)
            nxt.t2h[t].entries = deque(cur.fifos.t2h[t].entries)

        # Apply core intents and host ops. FIFO-02: push+pop when full keeps occupancy.
        for t in range(N_THREADS):
            core_pop = core_nxt.fifo_pull == t
            core_push = core_nxt.fifo_push if core_nxt.fifo_push and core_nxt.fifo_push[0] == t else None
            host_push = None
            host_pop = False
            for op in host_ops:
                if op[0] == "push" and op[1] == t:
                    host_push = op
                if op[0] == "pull" and op[1] == t:
                    host_pop = True

            # host→thread: host_push + core PULL
            h = nxt.h2t[t].entries
            if host_push and core_pop:
                # pop then push (or keep occupancy if was full and push would drop — keep)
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

            # thread→host: core PUSH + host_pull
            q = nxt.t2h[t].entries
            if core_push and host_pop:
                if q:
                    q.popleft()
                _, tag, data = core_push
                if len(q) < HOST_FIFO_DEPTH:
                    q.append((tag & 3, data & 0xFF))
                elif len(q) == HOST_FIFO_DEPTH:
                    # FIFO-02: was full, pop then push → occupancy unchanged
                    pass
            else:
                if host_pop and q:
                    q.popleft()
                if core_push:
                    _, tag, data = core_push
                    if len(q) < HOST_FIFO_DEPTH:
                        q.append((tag & 3, data & 0xFF))

        # Register status (FIFO-03)
        for t in range(N_THREADS):
            for bank in (nxt.h2t[t], nxt.t2h[t]):
                n = len(bank.entries)
                bank.count_r = n
                bank.empty_r = n == 0
                bank.full_r = n >= HOST_FIFO_DEPTH
        return nxt


class Core:
    def compute(self, cur: ChipView) -> CoreState:
        nxt = deepcopy(cur.core)
        nxt.issued = [None, None]
        nxt.dmem_store = None
        nxt.fifo_pull = None
        nxt.fifo_push = None
        nxt.map_err_set = [False, False]

        # Apply MAP losers from previous pin resolve (committed)
        for t, _lp in cur.pins.map_losers:
            nxt.threads[t].map_err = True

        slot = cur.core.parity  # CON-01: parity == thread id
        nxt.parity = 1 - cur.core.parity

        if not cur.run:
            return nxt

        th = nxt.threads[slot]
        if th.enable_holdoff:
            th.enable_holdoff = False
            return nxt
        if not th.enabled or th.waiting:
            # Empty slot (CON-01). Waiting threads stay waiting until wake (below).
            self._try_wake(cur, nxt, slot)
            if nxt.threads[slot].waiting or not nxt.threads[slot].enabled:
                return nxt
            th = nxt.threads[slot]

        # Execute X for `slot`
        self._execute(cur, nxt, slot)
        return nxt

    def _try_wake(self, cur: ChipView, nxt: CoreState, t: int) -> None:
        th = nxt.threads[t]
        if not th.waiting:
            return
        # CON-07: FIFO/lane changes visible at first slot after the change.
        # Registered FIFO status is from committed fifos.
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
            th.ill = True  # CORE-13
            th.pc = next_pc
            return

        if op == Op.SET:
            credit = cur.lanes[t].credit
            if d["timed"] and credit < 1:
                return  # stall CORE-05/06: no side effects
            req = LaneReq(
                kind="set",
                mask=d["mask"],
                val=d["val"],
                oe=d["oe"],
                timed=d["timed"],
            )
            if d["timed"]:
                raise NotImplementedError("timed SET needs real lane")
            nxt.issued[t] = req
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
            if self._eval_cond(th, d["cond"]):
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
                    # PC does not advance (re-execute)
                return
            # Pop: record intent; data from committed queue head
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
            elif spr == Spr.PC:
                th.regs[d["rd"]] = th.pc & 0x7F  # CORE-09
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
                from .isa import ID_V2

                th.regs[d["rd"]] = ID_V2
                th.z = False
            else:
                th.regs[d["rd"]] = 0
                th.z = True
            th.pc = next_pc
            return

        if op == Op.MTS:
            spr = d["spr"]
            val = th.regs[d["rs"]] & 0xFF
            if spr == Spr.PC:
                th.pc = val & 0x7F
                return
            if spr == Spr.SIG:
                other = 1 - t
                nxt.threads[other].sig_pending = True  # ISA-01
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

        # Reserved / unknown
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

    def _eval_cond(self, th: ThreadState, cond: int) -> bool:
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
        if cond == JmpCond.ERR:
            return self._err_byte(th) != 0
        if cond == JmpCond.ARB:
            return th.arb
        return False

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
    """v2 ISS top-level. Public API is part of the G0-2 contract."""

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
        self._dmem_blk = Dmem()

        self.core = CoreState()
        self.lanes = [LaneState(), LaneState()]
        self.pins = PinState()
        self.fifos = FifosState()
        self.symbols = dict(image.symbols)

        self._run = False
        self._enable = [False, False]
        self._prev_enable = [False, False]
        self.cycle = 0
        self.trace: list[dict[str, Any]] = []
        self._host_ops: list[tuple] = []
        self._started = False

        # Apply START_PC from cfg without enabling yet
        for t in range(N_THREADS):
            self.core.threads[t].pc = self._cfg.threads[t].start_pc & 0x7F

    # --- public API ---

    @property
    def run(self) -> bool:
        return self._run

    @run.setter
    def run(self, v: bool) -> None:
        self._run = bool(v)

    @property
    def enable(self) -> list[bool]:
        return list(self._enable)

    @enable.setter
    def enable(self, v: list[bool]) -> None:
        self._enable = [bool(v[0]), bool(v[1]) if len(v) > 1 else False]

    @property
    def pad_out(self) -> list[int]:
        return list(self.pins.pad_out)

    @property
    def pad_oe(self) -> list[int]:
        return list(self.pins.pad_oe)

    @property
    def dmem(self) -> bytearray:
        if any(self._enable):
            raise PermissionError("host DMEM access while a thread is enabled")
        return self._dmem.data

    def host_push(self, t: int, byte: int, last: bool = False, cmd: bool = False) -> bool:
        """Push into host→thread FIFO. Returns False if full.

        Ops are applied on the next `step()` together with core FIFO intents
        (FIFO-02 same-cycle push/pop). Between steps, call `step` to commit.
        """
        full = len(self.fifos.h2t[t].entries) >= HOST_FIFO_DEPTH
        self._host_ops.append(("push", t, byte & 0xFF, last, cmd))
        return not full

    def host_pull(self, t: int) -> tuple[int, int] | None:
        """Pull from thread→host FIFO. Returns current head (tag, data) or None.

        The pop is applied on the next `step()` (may coincide with a core PUSH).
        """
        if not self.fifos.t2h[t].entries:
            self._host_ops.append(("pull", t))
            return None
        tag, data = self.fifos.t2h[t].entries[0]
        self._host_ops.append(("pull", t))
        return (tag, data)

    def host_flush(self, pad_in: list[int] | None = None) -> None:
        """Apply pending host FIFO ops with RUN held (no thread X required)."""
        was = self._run
        self._run = False
        self.step(pad_in if pad_in is not None else [1] * N_PINS)
        self._run = was

    def step(self, pad_in: list[int]) -> None:
        if len(pad_in) != N_PINS:
            raise ValueError("pad_in must have 8 entries")
        pad_in = [p & 1 for p in pad_in]

        # CORE-12: enable rising is registered this cycle; first X is the first
        # matching slot *after* that (enable_holdoff).
        for t in range(N_THREADS):
            if self._enable[t] and not self._prev_enable[t]:
                self._on_enable(t)
                self.core.threads[t].enable_holdoff = True
            self.core.threads[t].enabled = self._enable[t]
        self._prev_enable = list(self._enable)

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
        )

        slot = self.core.parity
        core_nxt = self._core_blk.compute(cur)
        lane_nxt = [self._lanes_blk[t].compute(cur) for t in range(N_THREADS)]
        pin_nxt = self._pins_blk.compute(cur)
        fifo_nxt = self._fifos_blk.compute(cur, core_nxt, self._host_ops)

        # DMEM store at commit
        if core_nxt.dmem_store is not None:
            addr, val = core_nxt.dmem_store
            self._dmem.data[addr % DMEM_BYTES] = val & 0xFF

        # Apply MAP from pin_nxt into core at commit (same commit, after pin resolve
        # used committed lanes — losers refer to this cycle's drive conflict).
        for t, _lp in pin_nxt.map_losers:
            core_nxt.threads[t].map_err = True

        # Commit
        self.core = core_nxt
        self.lanes = lane_nxt
        self.pins = pin_nxt
        self.fifos = fifo_nxt
        self._host_ops = []

        executed = None
        if self._run and self.core.threads[slot].enabled:
            # slot was the parity at start; after compute parity flipped
            # Re-derive: previous parity was slot
            if not (
                # empty if was waiting at start of execute — approximate via trace pc change
                False
            ):
                executed = slot
        # Better: record from whether issued or pc advanced — use start-of-cycle waiting
        # Recompute emptiness from cur snapshot:
        empty = (not cur.run) or (not cur.core.threads[slot].enabled) or cur.core.threads[slot].waiting
        # But wake can clear waiting mid-compute and then execute — check if X ran:
        # Heuristic: if waiting cleared and instruction executed, not empty.
        # Track via comparing issued / fifo intents / pc vs cur
        ran = False
        if cur.run and cur.core.threads[slot].enabled:
            if cur.core.threads[slot].waiting:
                # may have woken and executed
                ran = not self.core.threads[slot].waiting or self.core.issued[slot] is not None
                # If still waiting and pc unchanged and no issue — empty
                if self.core.threads[slot].waiting and self.core.threads[slot].pc == cur.core.threads[slot].pc:
                    if self.core.issued[slot] is None and self.core.fifo_pull is None and self.core.fifo_push is None:
                        ran = False
            else:
                ran = True
        executed = slot if ran else None

        self.trace.append(
            {
                "cycle": self.cycle,
                "pc": [self.core.threads[0].pc, self.core.threads[1].pc],
                "slot": executed,
                "parity": slot,
                "accepted": [ln.accepting for ln in self.lanes],
                "lane_events": [],
                "pad_out": list(self.pins.pad_out),
                "pad_oe": list(self.pins.pad_oe),
            }
        )
        self.cycle += 1

    def _on_enable(self, t: int) -> None:
        th = self.core.threads[t]
        th.pc = self._cfg.threads[t].start_pc & 0x7F
        th.regs = [0, 0, 0, 0]
        th.z = th.c = th.last = th.cmd = False
        th.evf = 0
        th.waiting = False
        th.wait_reason = ""
        th.miss = th.under = th.overrun = th.arb = False
        th.map_err = th.cfg_err = th.ill = False
        th.sig_pending = False
        th.result_valid = False
        # Lane reset → idle drive (PIN-07)
        cfg = self._cfg.threads[t]
        lane = self.lanes[t]
        for lp in range(N_LOGICAL_PINS):
            mode = cfg.pinmode[lp]
            idle = cfg.pinidle[lp] & 1
            if mode == int(PinMode.PUSHPULL):
                lane.lp_drive[lp] = idle
                lane.lp_oe[lp] = 1
            elif mode == int(PinMode.OPENDRAIN):
                lane.lp_drive[lp] = idle
                lane.lp_oe[lp] = 0 if idle else 1
            else:
                lane.lp_oe[lp] = 0
        lane.credit = 3
        lane.accepting = None
