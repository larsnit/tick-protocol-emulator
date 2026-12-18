"""Tick v2 lane: timer, timed queue, bit engine, events (G0-3a).

Checkpoint 3a: Timer (TMR-01..06, 08..10), Queue (Q-01..11, Q-17), CON-03/10/11/12.
Engine and Events are minimal: just enough for timed SET, XFER, IN.T, tick-WAIT,
plain event WAIT, stretch / DEFAULT dry points. Not implemented here (G0-4 and
later): WAIT.Q, SMP_DLY, DRV_DLY, CLK_FOLLOW, ENG-13/14, PIN-08, SIG, CRC.

Structure (ISS-01): `Timer`, `Queue`, `Engine`, `Events` each expose
``compute(...)``; ``Lane.compute`` composes them and reads only *committed*
state of other blocks (``cur``). In-cycle dependencies inside the lane are the
reviewed exceptions, each marked by an EXCEPTION comment carrying its ID.

Cycle convention (ISS-07 / CON-02): a request issued by the core in X of cycle
``n`` is in ``cur.core.issued`` during cycle ``n+1`` (its acceptance cycle ``a``).
Everything the core reads from the lane (credit, wake, complete, tick, ...) is a
register committed at the end of the previous cycle (LANE-04, SYS-04).
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from .cfg2 import ThreadCfg, enable_ok
from .isa import (
    N_LOGICAL_PINS,
    MissPolicy,
    PinMode,
    TickSource,
    WaitTc,
    XferMode,
)

if TYPE_CHECKING:  # pragma: no cover
    from .iss2 import ChipView

TICK_BIT = 0x10  # EVF[4] / WAIT evmask[4]
ACCUM_STEP = 16  # one cycle in 20.4 fixed point (TMR-01)
PER_MIN = 16  # PER < 1.0 behaves as 1.0 (TMR-01)
QUEUE_CAPACITY = 3  # input register + active + pending (Q-01)


# ---------------------------------------------------------------------------
# Shared types
# ---------------------------------------------------------------------------


@dataclass
class LaneReq:
    kind: str  # set | xfer | in | wait | evclr | rx_take | err_clr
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
class Job:
    """Bit-engine job. ``sh_out`` / ``sh_in`` are real shift registers (ENG-02)."""

    mode: int
    n_bits: int
    data: int
    msb_first: bool = True
    bits_done: int = 0
    default: bool = False  # the MISS default job (Q-08): registers no result
    line_bit: Optional[int] = None  # DOUT level this job last drove (ENG-08)
    arb_lost: bool = False  # ENG-14: ARB set during this job; DOUT 1 for the rest
    half: int = 0  # 0 = next tick is leading, 1 = trailing (engine clock only)
    sh_out: int = 0
    sh_in: int = 0
    result: int = 0


@dataclass
class TimedEntry:
    kind: str  # set | xfer | in | wait
    mask: int = 0
    val: int = 0
    oe: bool = False
    lp: int = 0
    job: Optional[Job] = None
    wait_mask: int = 0
    wait_tc: int = 0
    act_cycle: int = -1  # WAIT.Q: cycle it became active (Q-13 counts later cycles only)


@dataclass
class TimerState:
    running: bool = False
    accum: int = 0  # 20.4 fixed point, += 16 per cycle
    phase_left: int = 0
    time: int = 0  # 16 bit, wraps (TMR-08)


@dataclass
class LaneState:
    # --- original G0-2 fields -------------------------------------------------
    credit: int = QUEUE_CAPACITY
    accepting: Optional[LaneReq] = None
    lp_drive: list[int] = field(default_factory=lambda: [1] * N_LOGICAL_PINS)
    lp_oe: list[int] = field(default_factory=lambda: [0] * N_LOGICAL_PINS)
    complete: bool = False  # one-cycle pulse: a wake-producing op completed
    enable_rise: bool = False
    # --- timer ---------------------------------------------------------------
    timer: TimerState = field(default_factory=TimerState)
    tick: bool = False  # tick consumed in the cycle just committed
    tick_r: bool = False  # registered tick, consumed in the NEXT cycle (TMR-05)
    # --- queue ---------------------------------------------------------------
    inp: Optional[TimedEntry] = None
    active: Optional[TimedEntry] = None
    pending: Optional[TimedEntry] = None
    stretching: bool = False
    stretch_pulling: bool = False
    stretch_save: Optional[tuple[int, int]] = None
    stretch_tick: int = -1  # Q-17 (0.2.7): the tick that started the stretch
    cancel_arm: bool = False  # registered cancel: clears everything next cycle (Q-10)
    # --- sticky errors, results ---------------------------------------------
    miss: bool = False
    overrun: bool = False
    arb: bool = False
    result: int = 0
    result_valid: bool = False
    int_bit: int = 0  # IN.T result bit
    # --- wake / events --------------------------------------------------------
    wake: bool = False  # level: thread may resume (cleared by the next wait/IN.T accept)
    evf: int = 0
    ev_pending: int = 0
    ev_wait: Optional[tuple[int, int]] = None  # plain event WAIT: (mask[3:0], tc)
    pin_prev: list[int] = field(default_factory=lambda: [1] * N_LOGICAL_PINS)
    # --- traps ---------------------------------------------------------------
    trap_req: bool = False
    trap_vec: int = 0
    trap_ev: bool = False  # the registered trap is an event trap: EVF = winner (EV-06)
    # --- G0-4b ------------------------------------------------------------------
    gate_open: bool = True  # PIN-08: level of the OE-gate event (registered)
    drv_q: Optional[tuple] = None  # ENG-12: (action cycle, bit, job) of a delayed DOUT drive
    smp_q: Optional[list] = None  # ENG-11/TMR-11: [cycle or -1 (await rise), job, last]
    clk_release_at: int = -1  # Q-17: CLK_LP released DRV_DLY after the data drive
    follow_wait: bool = False  # TMR-11: timer held until CLK_LP is visible high
    # --- debug ---------------------------------------------------------------
    log: list[str] = field(default_factory=list)

    @property
    def timer_running(self) -> bool:
        return self.timer.running

    @property
    def time(self) -> int:
        return self.timer.time

    @property
    def active_kind(self) -> Optional[str]:
        return self.active.kind if self.active else None

    @property
    def pending_kind(self) -> Optional[str]:
        return self.pending.kind if self.pending else None

    @property
    def occupancy(self) -> int:
        return sum(e is not None for e in (self.inp, self.active, self.pending))


class _Ctx:
    """Per-cycle read-only view plus a few scratch flags for one lane."""

    def __init__(self, cur: "ChipView", t: int, prev: LaneState):
        self.cur = cur
        self.t = t
        self.cfg: ThreadCfg = cur.cfg.threads[t]
        self.prev = prev
        self.vis = [_vis_lp(cur, t, lp) for lp in range(N_LOGICAL_PINS)]
        # scratch
        self.done_trailing = False  # an engine-clock job completed on its trailing tick
        self.pin_tick = False  # pin-edge tick in this cycle (TMR-06)
        self.in_tick = False  # inside tick consumption: drives are "caused by a tick"
        self.arb_lost_now = False  # ENG-14: a job lost arbitration in this cycle
        self.late_at: Optional[int] = None  # Q-17 (0.2.7): action cycle of a late-lead drive
        self.cmd: "TimerCmd" = None  # type: ignore[assignment]  # this cycle's timer command
        self.tick_lead = True  # this cycle's tick goes to the clock's active level
        self.activated = False  # an entry became active since stretch start


@dataclass
class TimerCmd:
    start: bool = False  # (re)start: CON-12 accept, CON-10 re-arm
    stop: bool = False


# ---------------------------------------------------------------------------
# Pin helpers (CON-05 path: always through PinUnit)
# ---------------------------------------------------------------------------


def _vis_lp(cur: "ChipView", t: int, lp: int) -> int:
    from .iss2 import PinUnit

    cfg = cur.cfg.threads[t]
    return PinUnit.visible_phys(cur, cfg.pinmap[lp] & 7, bool(cfg.glitch & (1 << lp)))


def _drive_lp(st: LaneState, cfg: ThreadCfg, lp: int, bit: int, oe: bool = True) -> None:
    if cfg.pinmode[lp] == int(PinMode.INPUT):
        return  # PIN-04
    st.lp_drive[lp] = bit & 1
    st.lp_oe[lp] = 1 if oe else 0


def _do_set(st: LaneState, cfg: ThreadCfg, mask: int, val: int, oe: bool) -> None:
    for i in range(N_LOGICAL_PINS):
        if not (mask & (1 << i)):
            continue
        if cfg.pinmode[i] == int(PinMode.INPUT):
            continue  # PIN-04
        bit = 1 if (val & (1 << i)) else 0
        if oe:
            st.lp_oe[i] = bit
        else:
            st.lp_drive[i] = bit
            st.lp_oe[i] = 1


def _apply_idle(st: LaneState, cfg: ThreadCfg) -> None:
    """PIN-07 idle drive (after enable and after a trap / cancel)."""
    for lp in range(N_LOGICAL_PINS):
        mode = cfg.pinmode[lp]
        idle = cfg.pinidle[lp] & 1
        if mode == int(PinMode.PUSHPULL):
            st.lp_drive[lp] = idle
            st.lp_oe[lp] = 1
        elif mode == int(PinMode.OPENDRAIN):
            st.lp_drive[lp] = idle
            st.lp_oe[lp] = 0 if idle else 1
        else:
            st.lp_oe[lp] = 0


# ---------------------------------------------------------------------------
# Timer (TMR)
# ---------------------------------------------------------------------------


class Timer:
    def compute(
        self,
        prev: TimerState,
        *,
        per_fp: int,
        phase: int,
        cmd: TimerCmd,
        count_ticks: bool,
        resync: bool = False,
    ) -> tuple[TimerState, bool]:
        """Next timer state and the registered tick for the next cycle (TMR-05).

        CON-12 / CON-10: on ``cmd.start`` the countdown already runs in this
        cycle, so ``PHASE >= 1`` gives the first tick at start + PHASE and
        ``PHASE == 0`` gives start + PER (accum += 16 per cycle, accum -= PER on
        tick). A stop clears accum and phase counter (TMR-03).
        """
        # TMR-04: stop and start never happen in the same cycle.
        assert not (cmd.start and cmd.stop), "TMR-04: stop and start in the same cycle"
        nxt = deepcopy(prev)
        if cmd.stop:
            nxt.running = False
            nxt.accum = 0
            nxt.phase_left = 0
            return nxt, False
        if cmd.start:
            nxt.running = True
            nxt.accum = 0
            nxt.phase_left = phase & 0xFFFF
            nxt.time = 0
        elif resync and nxt.running:
            nxt.accum = 0  # TMR-11: next interval counted from the visible rise
            nxt.phase_left = 0
        tick_next = False
        if nxt.running:
            nxt.time = (nxt.time + 1) & 0xFFFF  # value at start of cycle s+k is k
            if count_ticks:
                if nxt.phase_left > 0:
                    nxt.phase_left -= 1
                    tick_next = nxt.phase_left == 0
                else:
                    per_eff = max(per_fp, PER_MIN)
                    nxt.accum += ACCUM_STEP
                    if nxt.accum >= per_eff:
                        nxt.accum -= per_eff
                        tick_next = True
        return nxt, tick_next


# ---------------------------------------------------------------------------
# Events (EV): minimal pin/host events + plain event WAIT (3a stub of 3c)
# ---------------------------------------------------------------------------


@dataclass
class EvOut:
    now: int = 0  # EV0..EV3 as a WAIT sees them this cycle
    live: int = 0  # EV0..EV3 detected in this cycle, ignoring pending (WAIT.Q, Q-13)
    trap_ei: Optional[int] = None  # lowest-index event trap requested this cycle (EV-06)
    pend: int = 0  # pending flags after this cycle's EVCLR and edges, before any WAIT consumes


class Events:
    @staticmethod
    def _active(ctx: _Ctx, ei: int) -> bool:
        e = ctx.cfg.events[ei]
        cur, t = ctx.cur, ctx.t
        if e.kind == 6:  # host data available
            return not cur.fifos.h2t[t].empty_r
        if e.kind == 7:  # host space available
            return not cur.fifos.t2h[t].full_r
        if e.kind == 8:  # SIG: the other thread wrote MTS SIG (EV-02)
            return bool(cur.core.sig_to[t])
        if e.kind > 8:  # reserved (rejected at enable)
            return False
        now = ctx.vis[e.pin & 3]
        prev = ctx.prev.pin_prev[e.pin & 3]
        if e.kind == 0:
            return now == 0
        if e.kind == 1:
            return now == 1
        if e.kind == 2:
            return prev == 0 and now == 1
        if e.kind == 3:
            return prev == 1 and now == 0
        qual = ctx.vis[e.qual & 3]
        if e.kind == 4:
            return qual == 1 and prev == 1 and now == 0
        if e.kind == 5:
            return qual == 1 and prev == 0 and now == 1
        return False

    def compute(
        self,
        ctx: _Ctx,
        st: LaneState,
        req: Optional[LaneReq],
        cmd: TimerCmd,
    ) -> EvOut:
        prev = ctx.prev
        clr = (req.mask & 0xF) if (req is not None and req.kind == "evclr") else 0
        pend = prev.ev_pending & ~clr  # clear first, then set: no lost edge (EV-05)
        now = 0
        live = 0
        for ei in range(4):
            e = ctx.cfg.events[ei]
            act = self._active(ctx, ei)
            if act:
                live |= 1 << ei
            if (e.latched and e.kind in (2, 3, 4, 5)) or e.kind == 8:  # SIG always latched
                if act:
                    pend |= 1 << ei
                if pend & (1 << ei):
                    now |= 1 << ei
            elif act:
                now |= 1 << ei
        st.ev_pending = pend

        # EV-06: event traps fire on the live event (not on pending); the lower
        # index wins. EV-07: pin-event traps are suppressed in the first cycle
        # after the enable edge (host-data / host-space traps are not).
        trap_ei = None
        for ei in range(4):
            e = ctx.cfg.events[ei]
            if not e.trap or not self._active(ctx, ei):
                continue
            if prev.enable_rise and e.kind < 6:
                continue
            trap_ei = ei
            break

        # Plain event WAIT (no TICK in mask): wait setup, not a queue entry.
        entry_stop = False
        if req is not None and req.kind == "wait" and not (req.wait_mask & TICK_BIT):
            st.ev_wait = (req.wait_mask & 0xF, req.wait_tc)
            st.wake = False
            entry_stop = req.wait_tc in (int(WaitTc.REARM), int(WaitTc.IDLE))  # TMR-03
        comp_start = comp_stop = False
        if st.ev_wait is not None:
            mask, tc = st.ev_wait
            fired = mask & now
            if fired:
                st.evf = fired
                st.ev_pending &= ~fired
                st.wake = True
                st.complete = True
                st.ev_wait = None
                st.log.append("wait_event")
                comp_start = tc == int(WaitTc.REARM)
                comp_stop = tc == int(WaitTc.STOP)
        # EXCEPTION CON-10: re-arm acts in cycle v (the cycle the event is visible),
        # so the timer command depends on this cycle's event result. If the event is
        # visible in the entry cycle itself, the re-arm subsumes the entry stop.
        if comp_start:
            cmd.start = True
        elif entry_stop or comp_stop:
            cmd.stop = True
        return EvOut(now=now, live=live, trap_ei=trap_ei, pend=pend)


# ---------------------------------------------------------------------------
# Engine (ENG): minimal bit engine for 3a (3b hardens it)
# ---------------------------------------------------------------------------


class Engine:
    @staticmethod
    def load(job: Job) -> None:
        """Load the shift registers. Bit order is captured here (ENG-01)."""
        job.sh_in = 0
        sh = job.data & 0xFF
        if job.msb_first:
            for _ in range(8 - min(job.n_bits, 8)):
                sh = (sh << 1) & 0xFF  # left-justify so the next bit is always bit 7
        job.sh_out = sh

    @staticmethod
    def _out_bit(job: Job) -> int:
        if job.mode == int(XferMode.IN):
            return 1  # ENG-13: in-jobs release DOUT (ENG-14 is in _drive_dout)
        return (job.sh_out >> 7) & 1 if job.msb_first else job.sh_out & 1

    @staticmethod
    def _advance(job: Job) -> None:
        if job.msb_first:
            job.sh_out = (job.sh_out << 1) & 0xFF
        else:
            job.sh_out >>= 1

    def _drive(self, ctx: _Ctx, st: LaneState, job: Job) -> None:
        bit = self._out_bit(job)
        d = ctx.cfg.drv_dly & 0x3F
        if ctx.late_at is not None and ctx.late_at > ctx.cur.cycle:
            st.drv_q = (ctx.late_at, bit, job)  # Q-17 (0.2.7): missed tick + DRV_DLY
            return
        if ctx.in_tick and d:
            # ENG-12: a DOUT drive caused by a tick has action cycle tick + DRV_DLY.
            st.drv_q = (ctx.cur.cycle + d, bit, job)
            return
        self._drive_dout(ctx.cfg, st, job, bit)

    @staticmethod
    def _drive_dout(cfg: ThreadCfg, st: LaneState, job: Job, bit: int) -> None:
        if job.arb_lost:
            bit = 1  # ENG-14: also a drive decided before the loss but acting after it
        dout = cfg.dout_lp & 3
        # ENG-13: an in-job drives 1 with OE unchanged (open-drain: release).
        oe = bool(st.lp_oe[dout]) if job.mode == int(XferMode.IN) else True
        _drive_lp(st, cfg, dout, bit, oe)
        job.line_bit = bit

    @staticmethod
    def follow(cfg: ThreadCfg) -> bool:
        """TMR-11 applies: CLK_FOLLOW, timer source, engine clock, open-drain CLK_LP."""
        return bool(
            cfg.clk_follow
            and cfg.clk_en
            and cfg.tick_source == int(TickSource.TIMER)
            and cfg.pinmode[cfg.clk_lp & 3] == int(PinMode.OPENDRAIN)
        )

    def sample(self, ctx: _Ctx, st: LaneState, job: Job, release: bool = False) -> None:
        """A sample tick. ENG-11: taken SMP_DLY cycles later; TMR-11: a sample on
        the tick that releases CLK_LP waits for the visible rise first."""
        d = ctx.cfg.smp_dly & 0xF
        if release and self.follow(ctx.cfg):
            st.smp_q = [-1, job, False]
        elif ctx.in_tick and d:
            st.smp_q = [ctx.cur.cycle + d, job, False]
        else:
            self._sample(ctx, st, job)

    @staticmethod
    def _sample(ctx: _Ctx, st: LaneState, job: Job) -> None:
        bit = ctx.vis[ctx.cfg.din_lp & 3]
        # ENG-08: during `both` on an open-drain DOUT, a driven 1 sampled as 0.
        if (
            job.mode == int(XferMode.BOTH)
            and ctx.cfg.pinmode[ctx.cfg.dout_lp & 3] == int(PinMode.OPENDRAIN)
            and job.line_bit == 1
            and bit == 0
        ):
            st.arb = True
            if not job.arb_lost:
                job.arb_lost = True
                ctx.arb_lost_now = True  # ENG-14: ARB trap cause
        if job.msb_first:
            job.sh_in = ((job.sh_in << 1) | bit) & 0xFFFF
        else:
            job.sh_in = (job.sh_in >> 1) | (bit << 15)

    @staticmethod
    def justify(job: Job) -> int:
        """Right-justify a received word (LSB-first words fill from the top)."""
        res = job.sh_in
        if not job.msb_first:
            for _ in range(16 - job.n_bits):
                res >>= 1
        return res & 0xFFFF

    def compute(self, ctx: _Ctx, st: LaneState, job: Job, action: str) -> bool:
        """One engine action on ``job``; returns True if the job completed.

        ``activate``: job became active (CPHA = 0 drives its first bit, ENG-05).
        ``late_lead``: job became active during a stretch with CPHA = 1; the
        leading action that was missed is done now (Q-17: data first).
        ``tick``: consume one tick (ENG-03 / ENG-04).
        """
        cfg = ctx.cfg
        drives = True  # ENG-13: in-jobs drive too (always 1, see _out_bit)
        samples = job.mode in (int(XferMode.IN), int(XferMode.BOTH))
        drive_clk = cfg.tick_source == int(TickSource.TIMER)
        active_level = 0 if cfg.cpol else 1

        if action == "activate":
            if cfg.clk_en and not cfg.cpha and drives:
                self._drive(ctx, st, job)
            return False

        if action == "late_lead":
            if cfg.clk_en and cfg.cpha and job.half == 0:
                if drives:
                    self._drive(ctx, st, job)
                if drive_clk:
                    _drive_lp(st, cfg, cfg.clk_lp, active_level)
                job.half = 1
            return False

        assert action == "tick"
        if cfg.clk_en:
            if job.half == 0:  # leading tick
                if cfg.cpha:
                    if drives:
                        self._drive(ctx, st, job)
                elif samples:
                    self.sample(ctx, st, job)
                if drive_clk:
                    _drive_lp(st, cfg, cfg.clk_lp, active_level)
                job.half = 1
                return False
            if cfg.cpha:  # trailing tick, CPHA = 1: sample, clock idle
                if samples:
                    self.sample(ctx, st, job, release=drive_clk)
                if drive_clk:
                    _drive_lp(st, cfg, cfg.clk_lp, 1 - active_level)
                self._advance(job)
            else:  # trailing tick, CPHA = 0: clock idle, drive the next bit
                if drive_clk:
                    _drive_lp(st, cfg, cfg.clk_lp, 1 - active_level)
                self._advance(job)
                if drives and job.bits_done + 1 < job.n_bits:
                    self._drive(ctx, st, job)
            job.half = 0
            job.bits_done += 1
            return job.bits_done >= job.n_bits
        # single-edge: one tick per bit, drive and sample on that tick. The sample
        # is of the visible level (CON-05); ARB compares it with the bit that was
        # on the wire before this tick's drive.
        if samples:
            self.sample(ctx, st, job)
        if drives:
            self._drive(ctx, st, job)
        self._advance(job)
        job.bits_done += 1
        return job.bits_done >= job.n_bits


# ---------------------------------------------------------------------------
# Queue (Q)
# ---------------------------------------------------------------------------


class Queue:
    def __init__(self, engine: Engine):
        self.engine = engine

    # -- helpers -------------------------------------------------------------

    def _activate(self, ctx: _Ctx, st: LaneState) -> None:
        """``st.active`` has just become the active entry."""
        ctx.activated = True
        a = st.active
        if a is not None and a.kind == "waitq":
            a.act_cycle = ctx.cur.cycle
            if a.wait_tc in (int(WaitTc.REARM), int(WaitTc.IDLE)):
                ctx.cmd.stop = True  # Q-15: rearm/idle stop the timer at activation
                ctx.cmd.start = False
        if a is not None and a.kind == "xfer":
            # EXCEPTION ENG-05: with CPHA = 0 the first bit is driven in the cycle
            # the job becomes active (never at pending), so activation drives.
            self.engine.compute(ctx, st, a.job, "activate")  # type: ignore[arg-type]

    def _promote(self, ctx: _Ctx, st: LaneState) -> None:
        st.active = st.pending
        st.pending = None
        if st.active is not None:
            self._activate(ctx, st)

    def _start_stretch(self, ctx: _Ctx, st: LaneState) -> None:
        if st.stretching:
            return
        clk = ctx.cfg.clk_lp & 3
        st.stretching = True
        st.stretch_pulling = False
        st.stretch_save = (st.lp_drive[clk], st.lp_oe[clk])
        st.stretch_tick = ctx.cur.cycle
        ctx.activated = False
        st.log.append("stretch")

    @staticmethod
    def _trap(st: LaneState, vec: int) -> None:
        st.trap_req = True
        st.trap_vec = vec & 0x7F
        st.cancel_arm = True  # cancel (Q-10) takes effect in v+1
        st.log.append("trap")

    def _inject_default(self, ctx: _Ctx, st: LaneState) -> None:
        cfg = ctx.cfg
        job = Job(int(XferMode.OUT), 8, cfg.default_byte & 0xFF, msb_first=cfg.msb_first,
                  default=True)
        self.engine.load(job)
        st.active = TimedEntry("xfer", job=job)
        st.log.append("default")
        self._activate(ctx, st)

    def _finish_xfer(self, st: LaneState, job: Job) -> None:
        if job.default:
            return  # Q-08 (0.2.3): the default job registers no result, no OVERRUN
        res = job.data if job.mode == int(XferMode.OUT) else self.engine.justify(job)
        if st.result_valid:
            st.overrun = True  # ENG-07
        st.result = res
        st.result_valid = True

    def _complete_wait(self, st: LaneState, fired: int, tc: int, cmd: TimerCmd) -> None:
        st.evf = fired & 0x1F
        st.ev_pending &= ~(fired & 0xF)  # EV-04: consumed by the WAIT
        st.wake = True
        st.complete = True
        st.log.append("wait_tick" if fired & TICK_BIT else "wait_event")
        if tc == int(WaitTc.STOP):
            # G1-5 (TMR-04): a tick-WAIT completing in its acceptance cycle must
            # not also start the timer by CON-12; stop wins.
            cmd.start = False
            cmd.stop = True
        elif tc == int(WaitTc.REARM):
            cmd.start = True

    @staticmethod
    def _make_entry(ctx: _Ctx, req: LaneReq) -> TimedEntry:
        if req.kind == "set":
            return TimedEntry("set", mask=req.mask, val=req.val, oe=req.oe)
        if req.kind == "in":
            return TimedEntry("in", lp=req.lp)
        if req.kind == "xfer":
            job = Job(req.mode, req.n, req.data & 0xFF, msb_first=ctx.cfg.msb_first)
            Engine.load(job)
            return TimedEntry("xfer", job=job)
        if req.kind == "waitq":
            return TimedEntry("waitq", wait_mask=req.wait_mask & 0xF, wait_tc=req.wait_tc)
        assert req.kind == "wait"
        return TimedEntry("wait", wait_mask=req.wait_mask & 0x1F, wait_tc=req.wait_tc)

    # -- WAIT.Q (Q-12..Q-16) ----------------------------------------------------

    def _waitq_complete(self, ctx: _Ctx, st: LaneState, evo: EvOut, cmd: TimerCmd) -> None:
        a = st.active
        if a is None or a.kind != "waitq" or ctx.cur.cycle <= a.act_cycle:
            return
        if not (a.wait_mask & evo.live):
            return  # Q-13: only events detected after activation; pending ignored
        # EXCEPTION Q-14: on completion in v the next entry (pending, or accepted
        # in v) becomes active in v; with CPHA = 0 its first bit has action cycle v.
        st.log.append("waitq")
        tc = a.wait_tc
        self._promote(ctx, st)
        if tc == int(WaitTc.REARM):
            cmd.stop = False
            cmd.start = True  # CON-10 / Q-15: re-arm in v
        elif tc == int(WaitTc.STOP):
            cmd.start = False
            cmd.stop = True
        elif (st.active is not None and st.active.kind != "waitq" and not ctx.prev.timer.running
              and not cmd.stop):
            # Q-15: as if the next entry were accepted in v; a same-cycle stop
            # (WAIT ..., idle at entry) wins as in CON-12 (G1-5, TMR-04).
            cmd.start = True
        # G1-5 (TMR-04, Q-15): a WAIT.Q that became active here (nothing behind
        # a WAIT.Q starts the timer) applies its activation stop last.
        n = st.active
        if n is not None and n.kind == "waitq" and n.wait_tc in (int(WaitTc.REARM), int(WaitTc.IDLE)):
            cmd.start = False
            cmd.stop = True

    # -- tick consumption ----------------------------------------------------

    def _consume_active(self, ctx: _Ctx, st: LaneState, evo: EvOut, cmd: TimerCmd) -> None:
        """The registered tick is consumed by the active entry (CON-03, Q-04)."""
        a = st.active
        assert a is not None
        cfg = ctx.cfg
        if a.kind == "set":
            _do_set(st, cfg, a.mask, a.val, a.oe)
            self._promote(ctx, st)
        elif a.kind == "in":
            st.int_bit = ctx.vis[a.lp & 3]
            st.wake = True
            st.complete = True
            st.log.append("in_t")
            self._promote(ctx, st)
        elif a.kind == "xfer":
            assert a.job is not None
            if self.engine.compute(ctx, st, a.job, "tick"):
                ctx.done_trailing = cfg.clk_en
                if st.smp_q is not None and st.smp_q[1] is a.job:
                    st.smp_q[2] = True  # ENG-11: result registered with the last sample
                else:
                    self._finish_xfer(st, a.job)
                self._promote(ctx, st)
        else:  # wait: tick consumed, EVF.TICK, no MISS (Q-09)
            # EXCEPTION Q-09: an event visible in the same cycle as the tick adds
            # its EVF bit; the tick is still consumed (needs this cycle's events).
            fired = TICK_BIT | (a.wait_mask & evo.now & 0xF)
            self._complete_wait(st, fired, a.wait_tc, cmd)
            self._promote(ctx, st)

    def _dry_tick(self, ctx: _Ctx) -> bool:
        """Q-08 for a tick that finds no active entry (engine clock off or CPHA = 1)."""
        cfg = ctx.cfg
        if not cfg.clk_en:
            return True  # next tick with no active entry
        if cfg.cpha:  # next *leading* tick with no active entry
            if cfg.tick_source == int(TickSource.TIMER):
                return True  # idle engine clock: the next tick is leading
            return ctx.tick_lead
        return False  # CPHA = 0: dry point is the completing trailing tick

    def _event_scan(self, ctx: _Ctx, st: LaneState, evo: EvOut, cmd: TimerCmd) -> None:
        """Q-09: an earlier visible event completes a tick-WAIT and removes it."""
        for _ in range(2):
            a = st.active
            if a is not None and a.kind == "wait" and (a.wait_mask & evo.now & 0xF):
                self._complete_wait(st, a.wait_mask & evo.now & 0xF, a.wait_tc, cmd)
                self._promote(ctx, st)
                continue
            p = st.pending
            if p is not None and p.kind == "wait" and (p.wait_mask & evo.now & 0xF):
                st.pending = None
                self._complete_wait(st, p.wait_mask & evo.now & 0xF, p.wait_tc, cmd)
            break

    # -- compute -------------------------------------------------------------

    def compute(
        self,
        ctx: _Ctx,
        st: LaneState,
        req: Optional[LaneReq],
        evo: EvOut,
        cmd: TimerCmd,
    ) -> None:
        prev = ctx.prev
        cfg = ctx.cfg
        if cfg.tick_source == int(TickSource.PIN_EDGE):
            tick = ctx.pin_tick  # TMR-06: decided in this cycle (see Lane._pin_tick)
        else:
            tick = prev.tick_r  # TMR-05: decided from state at the end of the last cycle
        st.tick = tick
        running_prev = prev.timer.running

        ctx.in_tick = bool(tick)
        if tick:
            if st.active is not None and st.active.kind == "waitq":
                pass  # Q-12: while WAIT.Q is active a tick is neither consumed nor MISS
            elif st.active is not None:
                self._consume_active(ctx, st, evo, cmd)
            elif running_prev:
                # CON-11: timer running and a tick with no active entry.
                st.miss = True
                st.log.append("miss")
                pol = cfg.miss_policy
                if pol == int(MissPolicy.TRAP):
                    self._trap(st, cfg.miss_vec)
                elif pol in (int(MissPolicy.SEND_DEFAULT), int(MissPolicy.STRETCH)):
                    if self._dry_tick(ctx):
                        if pol == int(MissPolicy.SEND_DEFAULT):
                            self._inject_default(ctx, st)
                            self._consume_active(ctx, st, evo, cmd)
                        else:
                            self._start_stretch(ctx, st)

        ctx.in_tick = False
        # WAIT.Q completion before the accept, so an entry accepted in v lands
        # behind whatever the completion promoted (Q-14).
        self._waitq_complete(ctx, st, evo, cmd)

        # Accept (CON-02). A held input-register entry goes first; a fresh request
        # cannot meet a held one because credit would have been 0 (Q-06).
        incoming: list[tuple[TimedEntry, bool]] = []
        if st.inp is not None:
            incoming.append((st.inp, False))
            st.inp = None
        if req is not None and req.timed and req.kind in ("set", "xfer", "in", "wait", "waitq"):
            incoming.append((self._make_entry(ctx, req), True))
        fresh = False
        for entry, is_fresh in incoming:
            # Q-15: a WAIT.Q, and anything accepted behind one, never starts the timer.
            behind_waitq = entry.kind == "waitq" or any(
                x is not None and x.kind == "waitq" for x in (st.active, st.pending)
            )
            # EXCEPTION Q-05: no gaps. The entry is placed after this cycle's tick
            # has been applied, so an entry accepted in the cycle the active one
            # completes is active for the next tick (never a stranded pending).
            if st.active is None:
                st.active = entry
                self._activate(ctx, st)
            elif st.pending is None:
                st.pending = entry
            else:
                assert st.inp is None, "Q-06: input register overflow"
                st.inp = entry
            fresh = fresh or (is_fresh and not behind_waitq)
        if fresh and not running_prev and not cmd.stop:
            cmd.start = True  # CON-12 (also with a pin-edge source, TMR-09)

        self._event_scan(ctx, st, evo, cmd)

        # EXCEPTION Q-08: CPHA = 0 dry point is the trailing tick that completed the
        # active job with nothing pending and nothing accepted in this cycle.
        if ctx.done_trailing and st.active is None and cfg.clk_en and not cfg.cpha:
            pol = cfg.miss_policy
            if pol in (int(MissPolicy.SEND_DEFAULT), int(MissPolicy.STRETCH)):
                st.miss = True
                st.log.append("miss")
                if pol == int(MissPolicy.SEND_DEFAULT):
                    ctx.in_tick = True  # the default's first bit is caused by the tick
                    self._inject_default(ctx, st)
                    ctx.in_tick = False
                else:
                    self._start_stretch(ctx, st)

        # Q-06 invariants.
        assert not (st.pending is not None and st.active is None), "Q-06: pending without active"
        assert not (st.inp is not None and (st.active is None or st.pending is None)), "Q-06"


# ---------------------------------------------------------------------------
# Lane
# ---------------------------------------------------------------------------


class Lane:
    """One lane per thread: Timer + Queue + Engine + Events (LANE-01)."""

    def __init__(self, tid: int):
        self.tid = tid
        self.timer = Timer()
        self.events = Events()
        self.engine = Engine()
        self.queue = Queue(self.engine)

    # -- state transitions outside the normal path ---------------------------

    def _clear_queue(self, st: LaneState) -> None:
        st.inp = st.active = st.pending = None
        st.ev_wait = None
        st.stretching = False
        st.stretch_pulling = False
        st.stretch_save = None
        st.timer, _ = self.timer.compute(
            st.timer, per_fp=0, phase=0, cmd=TimerCmd(stop=True), count_ticks=False
        )
        st.tick_r = False
        st.cancel_arm = False
        st.credit = QUEUE_CAPACITY
        st.drv_q = None
        st.smp_q = None
        st.clk_release_at = -1
        st.follow_wait = False

    def _cancel(self, st: LaneState, cfg: ThreadCfg) -> None:
        """Q-10: clear every entry incl. the input register; pins to idle (PIN-07)."""
        self._clear_queue(st)
        _apply_idle(st, cfg)
        st.log.append("cancel")

    # -- stretch -------------------------------------------------------------

    def _stretch(self, ctx: _Ctx, st: LaneState) -> None:
        """Q-08 / Q-17 / PIN-09: hold only this lane's CLK_LP low (open-drain)."""
        if not st.stretching:
            return
        cfg = ctx.cfg
        clk = cfg.clk_lp & 3
        # EXCEPTION Q-17: a stretch ends the cycle a new entry becomes active, or
        # the timer stops (or on cancel); it never waits for a tick. Needs this
        # cycle's queue and timer results.
        if ctx.activated or not st.timer.running:
            d = cfg.drv_dly & 0x3F
            c = ctx.cur.cycle
            # Q-17 (0.2.7): the late data drive acts no earlier than the missed
            # tick + DRV_DLY (it replaces that tick's drive, ENG-12); CLK_LP is
            # held until DRV_DLY after it. CLK_LP is low here (the stretch began
            # on its falling tick), so holding it on is legal.
            data_at = max(c, st.stretch_tick + d) if (ctx.activated and d) else c
            if data_at > c and st.stretch_save is not None and not st.stretch_pulling \
                    and cfg.pinmode[clk] == int(PinMode.OPENDRAIN) and ctx.vis[clk] == 0:
                st.lp_drive[clk], st.lp_oe[clk] = 0, 1
                st.stretch_pulling = True
            if data_at > c:
                ctx.late_at = data_at
            if ctx.activated and d and st.stretch_pulling and st.stretch_save is not None:
                st.clk_release_at = data_at + d  # Q-17: data first, CLK_LP d later
            elif st.stretch_pulling and st.stretch_save is not None:
                st.lp_drive[clk], st.lp_oe[clk] = st.stretch_save
            st.stretching = False
            st.stretch_pulling = False
            if st.clk_release_at < 0:
                st.stretch_save = None
            st.log.append("stretch_end")
            a = st.active
            if ctx.activated and a is not None and a.kind == "xfer":
                self.engine.compute(ctx, st, a.job, "late_lead")  # type: ignore[arg-type]
            ctx.late_at = None
            return
        if cfg.pinmode[clk] != int(PinMode.OPENDRAIN):
            return  # only an open-drain CLK_LP can be held
        # Never pull CLK_LP while it is visible high (Q-08); once pulling, keep on.
        if not st.stretch_pulling and ctx.vis[clk] == 1:
            return
        st.lp_drive[clk] = 0
        st.lp_oe[clk] = 1
        st.stretch_pulling = True

    # -- registered tick for the next cycle ----------------------------------

    @staticmethod
    def _pin_tick(ctx: _Ctx) -> tuple[bool, bool]:
        """TMR-06: an edge on the effective tick pin visible in v is a tick in v.

        Both inputs are registers: the visible level now (synchroniser output,
        CON-05 path) and the visible level of the previous cycle (pin_prev).
        """
        # EXCEPTION TMR-06: pin edge visible in v is a tick in v
        cfg = ctx.cfg
        lp = (cfg.clk_lp if cfg.clk_en else cfg.tick_pin) & 3
        before = ctx.prev.pin_prev[lp]
        now = ctx.vis[lp]
        if cfg.clk_en:
            edge = now != before  # both edges with the engine clock
        elif cfg.tick_on_rise:
            edge = before == 0 and now == 1
        else:
            edge = before == 1 and now == 0
        active_level = 0 if cfg.cpol else 1
        return edge, now == active_level

    # -- compute -------------------------------------------------------------

    def compute(self, cur: "ChipView") -> LaneState:
        t = self.tid
        prev = cur.lanes[t]
        cfg = cur.cfg.threads[t]
        en_r = cur.core.enable_r[t]
        en_w = cur.enable_w[t]

        st = deepcopy(prev)
        st.accepting = None
        st.complete = False
        st.enable_rise = False
        st.tick = False
        st.trap_req = False
        st.trap_ev = False
        st.log = []
        ctx = _Ctx(cur, t, prev)
        st.pin_prev = list(ctx.vis)  # history follows the synchronised level always

        if en_w and not en_r and enable_ok(cfg):
            # CORE-12: lane reset + idle drive on enable rising (commits this cycle).
            st = LaneState()
            st.enable_rise = True
            st.pin_prev = list(ctx.vis)  # EV-07: edge history from the synchronised level
            _apply_idle(st, cfg)
            return st

        if not en_r:
            # Disable: cancel everything, stop the timer (TMR-03, Q-10).
            self._clear_queue(st)
            st.wake = False
            st.lp_oe = [0] * N_LOGICAL_PINS
            return st

        if not cur.run:
            # Lane frozen with its drive and OE state kept: the pad mux gates
            # OE with RUN (PIN-06), so idle drive from an enable while RUN = 0
            # appears when RUN goes to 1 (PIN-07).
            return st

        req = cur.core.issued[t]

        if prev.cancel_arm:
            # Q-10: cancel in v+1; cancel beats accept, so req is not accepted and
            # never starts the timer.
            self._cancel(st, cfg)
            return st

        st.accepting = req

        # Untimed requests act in their acceptance cycle (CON-02).
        if req is not None:
            if req.kind == "set" and not req.timed:
                _do_set(st, cfg, req.mask, req.val, req.oe)
            elif req.kind == "rx_take":
                st.result_valid = False
            elif req.kind == "err_clr":
                if req.mask & 0x01:
                    st.miss = False
                if req.mask & 0x04:
                    st.overrun = False
                if req.mask & 0x08:
                    st.arb = False
            if req.kind in ("in", "wait"):
                st.wake = False

        self._scheduled(ctx, st)

        pin_source = cfg.tick_source == int(TickSource.PIN_EDGE)
        if pin_source:
            ctx.pin_tick, ctx.tick_lead = self._pin_tick(ctx)

        cmd = TimerCmd()
        ctx.cmd = cmd
        evo = self.events.compute(ctx, st, req, cmd)
        self.queue.compute(ctx, st, req, evo, cmd)

        if ctx.arb_lost_now and cfg.arb_trap and not st.trap_req:
            # ENG-14: ARB as a trap cause with its own vector. Priority (0.2.5):
            # event traps > MISS trap > ARB trap; EVF unchanged, as for MISS.
            Queue._trap(st, cfg.arb_vec)
            st.log.append("arb_trap")

        if evo.trap_ei is not None:
            # EV-06: an event trap beats a MISS trap in the same cycle; it clears
            # only its own pending flag; EVF reports the winning event.
            ei = evo.trap_ei
            Queue._trap(st, ctx.cfg.events[ei].vector)
            st.trap_ev = True
            st.evf = 1 << ei
            # G1-Q2 (EV-05): a WAIT completing in the same cycle consumes
            # nothing; the trap clears only its own flag.
            st.ev_pending = evo.pend & ~(1 << ei)

        # TMR-11: the tick that releases an open-drain CLK_LP holds the timer
        # until CLK_LP is visible high (checked from the next cycle on).
        clk = cfg.clk_lp & 3
        resync = False
        if Engine.follow(cfg):
            if prev.follow_wait and ctx.vis[clk] == 1:
                st.follow_wait = False
                resync = True
            if st.tick and prev.lp_drive[clk] == 0 and prev.lp_oe[clk] and st.lp_drive[clk] == 1:
                st.follow_wait = True
        st.timer, timer_tick = self.timer.compute(
            prev.timer,
            per_fp=cfg.per_fp,
            phase=cfg.phase,
            cmd=cmd,
            count_ticks=not pin_source and not (st.follow_wait and not resync),
            resync=resync,
        )
        st.tick_r = False if pin_source else timer_tick

        self._stretch(ctx, st)

        # PIN-08: OE gate level, registered (gated in the pad mux).
        if cfg.oe_gate_mask & 0xF:
            e = cfg.events[cfg.oe_gate_ev & 3]
            st.gate_open = ctx.vis[e.pin & 3] == (1 if e.kind == 1 else 0)
        st.credit = QUEUE_CAPACITY - st.occupancy  # Q-01: registered, 0..3
        return st

    def _scheduled(self, ctx: _Ctx, st: LaneState) -> None:
        """Delayed engine actions that fall due in this cycle (ENG-11, ENG-12, Q-17,
        TMR-11). Each was decided in an earlier cycle and only acts now."""
        c = ctx.cur.cycle
        cfg = ctx.cfg
        if st.drv_q is not None and st.drv_q[0] == c:
            _, bit, job = st.drv_q
            Engine._drive_dout(cfg, st, job, bit)
            st.drv_q = None
        if st.clk_release_at == c:
            clk = cfg.clk_lp & 3
            if st.stretch_save is not None:
                st.lp_drive[clk], st.lp_oe[clk] = st.stretch_save
            st.stretch_save = None
            st.clk_release_at = -1
        elif st.clk_release_at > c:
            clk = cfg.clk_lp & 3
            st.lp_drive[clk], st.lp_oe[clk] = 0, 1  # still holding (Q-17)
        if st.smp_q is not None:
            if st.smp_q[0] == -1 and ctx.prev.follow_wait and ctx.vis[cfg.clk_lp & 3] == 1:
                st.smp_q[0] = c + (cfg.smp_dly & 0xF)  # TMR-11: rise + SMP_DLY
            if st.smp_q[0] == c:
                _, job, last = st.smp_q
                st.smp_q = None
                Engine._sample(ctx, st, job)
                if last:
                    self.queue._finish_xfer(st, job)
