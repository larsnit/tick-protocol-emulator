"""G0-4a: WAIT.Q (Q-12..Q-16) and SIG (ISA-01, EV-02, EV-04, EV-05), requirements 0.2.4.

Conventions as in test_lane_timer_queue.py (ISS-07). A pad level given to
step(M) is visible from v = M+2.
"""

from __future__ import annotations

import pytest

from tick.assembler import link_threads
from tick.isa import MissPolicy

from lanerig import HANG, IN, PP, lane0, pins, rig

FALL, RISE, SIG = 3, 2, 8
NOEV = {"kind": 1, "pin": 3}


def cfg(*evs, **kw):
    evs = list(evs) + [NOEV] * (4 - len(evs))
    d = lane0(per=10.0, phase=3,
              pins=pins((0, PP, 0), (1, IN, 1), (2, IN, 1), (3, PP, 0)), events=evs)
    d.update(kw)
    return d


def edges(**at):
    """edges(p1=M) : physical pin 1 low from cycle M; p2=... likewise."""
    lows = {int(k[1:]): v for k, v in at.items()}
    return lambda c: [0 if (p in lows and c >= lows[p]) else 1 for p in range(8)]


def log_cycles(r, what, t=0):
    return [c for c, tr in enumerate(r.chip.trace) if what in tr["lane_events"][t]]


# ---------------------------------------------------------------------------
# Q-12, Q-13, Q-14
# ---------------------------------------------------------------------------


def test_Q12_no_tick_consumed_no_miss_while_waitq_active():
    src = "SET.T lp0=1\n WAIT.Q ev0\n SET.T lp0=0\n" + HANG
    M = 120
    r = rig(src, cfg({"kind": FALL, "pin": 1}), ext=edges(p1=M))
    r.step(M + 40)
    v = M + 2
    t = r.ticks()
    first = t[0]
    during = [x for x in t if first < x <= v]
    assert len(during) >= 8, "precondition: the timer kept ticking"
    assert not any(rec.miss[0] for rec in r.recs if rec.cycle <= v), "a tick under WAIT.Q counted as MISS"
    assert all(r.at(c).pad_out[0] == 1 for c in range(first, v + 1)), "a tick was consumed"
    after = [x for x in t if x > v][0]
    assert r.at(after).pad_out[0] == 0 and r.at(after - 1).pad_out[0] == 1


def test_Q13_waitq_ignores_stale_latched_edge():
    """The v1 UART RX bug: an edge latched before the WAIT.Q must not complete it."""
    src = "LDI r3, 0\n" * 10 + "WAIT.Q ev0\n" + HANG
    r = rig(src, cfg({"kind": FALL, "pin": 1, "latched": True}), ext=edges(p1=5))
    r.step(80)
    assert log_cycles(r, "waitq") == []


def test_Q13_waitq_completes_on_fresh_edge_only_after_activation():
    src = "WAIT.Q ev0\n" + HANG
    probe = rig(src, cfg({"kind": FALL, "pin": 1}))
    probe.step(20)
    a = probe.timed_accepts()[0]  # accepted into an empty queue: active in a
    # edge visible exactly in a: not after activation -> ignored
    r = rig(src, cfg({"kind": FALL, "pin": 1}), ext=edges(p1=a - 2))
    r.step(40)
    assert log_cycles(r, "waitq") == []
    # edge visible in a+1 completes it in a+1
    r = rig(src, cfg({"kind": FALL, "pin": 1}), ext=edges(p1=a - 1))
    r.step(40)
    assert log_cycles(r, "waitq") == [a + 1]


def test_Q13_waitq_does_not_clear_latched_flag():
    """ev0 latched before; WAIT.Q ev0|ev1 completes on a later ev1 edge; ev0's pending is
    still there afterwards, and the thread's EVF is untouched by WAIT.Q."""
    src = "LDI r3, 0\n" * 8 + "WAIT.Q ev0|ev1\n" + "LDI r3, 0\n" * 12 + "WAIT ev0\n LDI r2, 4\n" + HANG
    r = rig(src, cfg({"kind": FALL, "pin": 1, "latched": True}, {"kind": FALL, "pin": 2}),
            ext=edges(p1=5, p2=40))
    r.step(120)
    wq = log_cycles(r, "waitq")
    assert wq == [42]
    assert r.at(42).evf[0] == 0, "WAIT.Q changed EVF"
    assert r.chip.core.threads[0].regs[2] == 4, "latched ev0 was cleared by WAIT.Q"


def test_Q14_next_entry_active_in_v():
    """CPHA 0: the pre-queued XFER's bit 7 has action cycle v (pad after step(v))."""
    src = "LDI r0, 0x80\n WAIT.Q ev0\n XFER r0, 8, out\n" + HANG
    t0 = cfg({"kind": FALL, "pin": 1}, clk_en=True, cpha=False, cpol=False,
             dout_lp=0, din_lp=1, clk_lp=3, per=6.0)
    M = 50
    r = rig(src, t0, ext=edges(p1=M))
    r.step(M + 30)
    v = M + 2
    assert log_cycles(r, "waitq") == [v]
    assert r.at(v - 1).pad_out[0] == 0
    assert r.at(v).pad_out[0] == 1


# ---------------------------------------------------------------------------
# Q-15: timer
# ---------------------------------------------------------------------------


def _q15(tc, behind="SET.T lp3=1\n", per=10.0, phase=3):
    src = "SET.T lp0=1\n WAIT.Q ev0" + (f", {tc}" if tc else "") + "\n" + behind + HANG
    M = 80
    r = rig(src, cfg({"kind": FALL, "pin": 1}, per=per, phase=phase), ext=edges(p1=M))
    r.step(M + 60)
    return r, M + 2, r.ticks()[0]


def test_Q15_rearm():
    r, v, t0 = _q15("rearm")
    t = r.ticks()
    assert not [x for x in t if t0 < x <= v], "rearm must stop the timer at activation"
    assert [x for x in t if x > v][0] == v + 3, "re-arm in v: tick 0 at v+PHASE"
    assert r.at(v + 3).pad_out[3] == 1 and r.at(v + 2).pad_out[3] == 0


def test_Q15_idle():
    r, v, t0 = _q15("idle")
    t = r.ticks()
    assert not [x for x in t if t0 < x <= v]
    assert [x for x in t if x > v][0] == v + 3, "idle: start as if the next entry were accepted in v"
    r2, v2, t02 = _q15("idle", behind="")
    assert not [x for x in r2.ticks() if x > t02], "idle with nothing behind must not start the timer"
    assert not any(rec.miss[0] for rec in r2.recs)


def test_Q15_stop():
    r, v, t0 = _q15("stop", behind="")
    t = r.ticks()
    assert len([x for x in t if t0 < x <= v]) >= 5, "stop keeps the timer running while waiting"
    assert not [x for x in t if x > v], "stop: timer stopped at completion"
    assert not any(rec.miss[0] for rec in r.recs)


def test_Q15_none_keeps_grid():
    r, v, t0 = _q15(None)
    t = r.ticks()
    grid = [x for x in t if x > v]
    assert grid and (grid[0] - t0) % 10 == 0, "tc 00 keeps the running timer's grid"


def test_Q15_entries_behind_waitq_never_start_timer():
    src = "WAIT.Q ev0\n SET.T lp3=1\n SET.T lp0=1\n" + HANG
    M = 80
    r = rig(src, cfg({"kind": FALL, "pin": 1}), ext=edges(p1=M))
    r.step(M + 40)
    v = M + 2
    t = r.ticks()
    assert not [x for x in t if x <= v], "an entry behind WAIT.Q started the timer"
    assert t[0] == v + 3
    assert not any(rec.running[0] for rec in r.recs if rec.cycle < v)


# ---------------------------------------------------------------------------
# Q-16
# ---------------------------------------------------------------------------


def test_Q16_trap_cancels_waitq():
    src = "start: WAIT.Q ev1\n SET lp0=1\n SET.T lp3=1\n" + HANG + "h: WAIT 0, idle\n" + "hh: JMP AL, hh\n"
    img = link_threads([src, HANG])
    t0 = cfg({"kind": FALL, "pin": 1, "trap": True, "vector": img.symbols["t0.h"]},
             {"kind": FALL, "pin": 2})
    r = rig(src, t0, ext=edges(p1=40, p2=70))
    r.step(110)
    assert log_cycles(r, "trap") == [42]
    assert r.at(43).occupancy[0] == 0
    assert log_cycles(r, "waitq") == []
    assert not any(rec.pad_out[3] for rec in r.recs)


# ---------------------------------------------------------------------------
# SIG: ISA-01, EV-02, EV-04, EV-05
# ---------------------------------------------------------------------------


def _sig_rig(t0src, t1src, ev_t0=None, ev_t1=None):
    p0 = pins((0, PP, 0), (1, IN, 1), (2, IN, 1), (3, PP, 0))
    p1 = pins((4, PP, 0), (5, IN, 1), (6, IN, 1), (7, PP, 0))
    c0 = lane0(pins=p0, events=(ev_t0 or [NOEV]) + [NOEV] * (4 - len(ev_t0 or [NOEV])))
    c1 = lane0(pins=p1, events=(ev_t1 or [NOEV]) + [NOEV] * (4 - len(ev_t1 or [NOEV])))
    return rig(t0src, c0, t1src, c1, enable=(True, True))


def _mts_sig_x(r, t=0):
    """Cycles in which thread t executed MTS SIG (X at the address of 'sig:')."""
    a = r.img.symbols[f"t{t}.sig"]
    return [b.cycle for x, b in zip(r.recs, r.recs[1:]) if b.slot == t and x.pc[t] == a]


def test_ISA01_sig_sets_other_threads_flag():
    t0 = "LDI r0, 1\n sig: MTS SIG, r0\n WAIT ev0\n LDI r2, 1\n" + HANG
    t1 = "WAIT ev0\n LDI r2, 1\n" + HANG
    r = _sig_rig(t0, t1, [{"kind": SIG}], [{"kind": SIG}])
    r.step(60)
    n = _mts_sig_x(r)[0]
    assert r.at(n + 1).complete[1], "T1's SIG visible in n+1 (registered, CON-07)"
    assert not r.at(n).complete[1]
    assert r.chip.core.threads[1].regs[2] == 1
    assert r.chip.core.threads[0].regs[2] == 0, "MTS SIG set the writer's own flag"


@pytest.mark.parametrize("when", ["before", "during"])
def test_EV05_sig_never_lost(when):
    delay_t0 = "LDI r3, 0\n" * (2 if when == "before" else 14)
    delay_t1 = "LDI r3, 0\n" * (14 if when == "before" else 2)
    t0 = delay_t0 + "LDI r0, 1\n sig: MTS SIG, r0\n" + HANG
    t1 = delay_t1 + "WAIT ev0\n LDI r2, 1\n" + HANG
    r = _sig_rig(t0, t1, None, [{"kind": SIG}])
    r.step(80)
    assert r.chip.core.threads[1].regs[2] == 1
    assert r.chip.core.threads[1].evf == 0b0001


def test_EV05_two_sigs_one_wait_one_completion():
    t0 = "LDI r0, 1\n sig: MTS SIG, r0\n MTS SIG, r0\n" + HANG
    t1 = "LDI r3, 0\n" * 12 + "WAIT ev0\n ADDI r2, 1\n WAIT ev0\n ADDI r2, 1\n" + HANG
    r = _sig_rig(t0, t1, None, [{"kind": SIG}])
    r.step(100)
    assert r.chip.core.threads[1].regs[2] == 1, "SIG is a flag, not a counter"


def test_EV04_sig_cleared_by_evclr():
    t0 = "LDI r0, 1\n sig: MTS SIG, r0\n" + HANG
    t1 = "LDI r3, 0\n" * 10 + "LDI r1, 1\n MTS EVCLR, r1\n WAIT ev0\n LDI r2, 1\n" + HANG
    r = _sig_rig(t0, t1, None, [{"kind": SIG}])
    r.step(80)
    assert r.chip.core.threads[1].regs[2] == 0


def test_EV02_sig_as_waitq_and_trap():
    # WAIT.Q on SIG: a SIG after activation completes it and releases a SET.T
    t1 = "start: WAIT.Q ev0\n SET.T lp3=1\n" + HANG
    t0 = "LDI r3, 0\n" * 10 + "LDI r0, 1\n sig: MTS SIG, r0\n" + HANG
    r = _sig_rig(t0, t1, None, [{"kind": SIG}])
    r.step(80)
    n = _mts_sig_x(r)[0]
    assert log_cycles(r, "waitq", 1) == [n + 1]
    # SIG trap on T1, not suppressed at enable
    t1 = "start: LDI r3, 0\n JMP AL, start\nh: LDI r2, 6\n" + HANG
    img = link_threads([t0, t1])
    r = _sig_rig(t0, t1, None, [{"kind": SIG, "trap": True, "vector": img.symbols["t1.h"]}])
    r.step(80)
    assert r.chip.core.threads[1].regs[2] == 6
    assert r.chip.core.threads[1].evf == 0b0001


# --- added after the G0-4 mutation re-run --------------------------------------


def test_Q13_waitq_promoted_on_tick_ignores_edge_in_that_cycle():
    """A WAIT.Q that becomes active by promotion (the SET.T ahead of it consumed
    its tick in T) does not complete on an edge visible in T itself."""
    src = "SET.T lp0=1\n WAIT.Q ev0\n" + HANG
    probe = rig(src, cfg({"kind": FALL, "pin": 1}))
    probe.step(30)
    T = probe.ticks()[0]
    r = rig(src, cfg({"kind": FALL, "pin": 1}), ext=edges(p1=T - 2))
    r.step(60)
    assert log_cycles(r, "waitq") == []
    r = rig(src, cfg({"kind": FALL, "pin": 1}), ext=edges(p1=T - 1))
    r.step(60)
    assert log_cycles(r, "waitq") == [T + 1]


def test_Q15_waitq_behind_waitq_never_starts_timer():
    """G1-5 formal finding (TMR-04): WAIT.Q (tc 00) completes with the timer
    stopped and the next entry is a WAIT.Q ..., idle. Q-15: the new WAIT.Q stops
    the timer as it becomes active, and nothing behind a WAIT.Q starts it, so
    the timer stays stopped (it was a start and a stop in the same cycle)."""
    src = "WAIT.Q ev0\n WAIT.Q ev1, idle\n" + HANG
    M = 40
    r = rig(src, cfg({"kind": FALL, "pin": 1}, {"kind": FALL, "pin": 2}), ext=edges(p1=M))
    r.step(M + 30)
    assert log_cycles(r, "waitq"), "precondition: the first WAIT.Q completed"
    assert not any(rec.running[0] for rec in r.recs)
