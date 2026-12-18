"""G0-3c: events and traps (EV-01..09, CON-08, CON-09, LANE-01), requirements 0.2.3.

Written from the requirements. Conventions as in test_lane_timer_queue.py
(ISS-07). A pad level given to step(M) is visible from v = M+2 (M+3 with the
filter). The enable is written before step 0, so the enable edge is cycle 0,
the lane runs from cycle 1 and T0's first X is cycle 2.
"""

from __future__ import annotations

import random

import pytest

from tick.assembler import link_threads
from tick.isa import MissPolicy, TickSource

from lanerig import HANG, IN, PP, lane0, pins, rig

# event kinds (v1): 0 low, 1 high, 2 rise, 3 fall, 4/5 qualified, 6 host data, 7 host space
LOW, HIGH, RISE, FALL, HDATA, HSPACE = 0, 1, 2, 3, 6, 7
NOEV = {"kind": HIGH, "pin": 3}  # lp3 idles high but no test enables it as a trap / waits on it


def evcfg(*evs, **kw):
    evs = list(evs) + [NOEV] * (4 - len(evs))
    d = lane0(per=8.0, pins=pins((0, PP, 0), (1, IN, 1), (2, IN, 1), (3, PP, 1)), events=evs)
    d.update(kw)
    return d


def fall_at(M, phys=1):
    return lambda c: [0 if (p == phys and c >= M) else 1 for p in range(8)]


def lane_log(r, t=0):
    return {c: tr["lane_events"][t] for c, tr in enumerate(r.chip.trace)}


def first_log(r, what, t=0):
    for c, tr in enumerate(r.chip.trace):
        if what in tr["lane_events"][t]:
            return c
    return None


def first_x_at(r, pc, t=0, after=0):
    """First cycle > after in which thread t executed X at address pc."""
    prev_pc = None
    for rec in r.recs:
        if rec.cycle > after and rec.slot == t and prev_pc == pc:
            return rec.cycle
        prev_pc = rec.pc[t]
    return None


# ---------------------------------------------------------------------------
# EV-03: one input path
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("filt", [False, True])
def test_EV03_single_input_path(filt):
    """A plain WAIT on a fall event, a pin-edge tick and an IN.T sample all see
    the same pad change first in the same cycle v."""
    M = 30
    v = M + (3 if filt else 2)
    p = pins((0, PP, 0), (1, IN, 1, filt), (2, IN, 1, filt), (3, PP, 1))
    # event path
    r = rig("WAIT ev0\n" + HANG, evcfg({"kind": FALL, "pin": 1}, pins=p), ext=fall_at(M))
    r.step(60)
    assert [rec.cycle for rec in r.recs if rec.complete[0]] == [v]
    # pin-edge tick on lp2 and IN.T of lp1: both pads fall in M
    t0 = evcfg(pins=p, tick_source=TickSource.PIN_EDGE, tick_on_rise=False, tick_pin=2)
    r2 = rig("IN.T lp1\n" + HANG, t0,
             ext=lambda c: [0 if (q in (1, 2) and c >= M) else 1 for q in range(8)])
    r2.step(60)
    assert r2.ticks() == [v]
    assert r2.at(v).complete[0]
    assert r2.chip.core.threads[0].c is False, "IN.T sampled the old level in the tick cycle"


# ---------------------------------------------------------------------------
# EV-04, EV-05: latched edges
# ---------------------------------------------------------------------------


def test_EV04_latched_cleared_by_wait():
    M = 10  # edge long before the WAIT runs
    src = "LDI r3, 0\n" * 12 + "WAIT ev0\n WAIT ev0\n" + HANG
    r = rig(src, evcfg({"kind": FALL, "pin": 1, "latched": True}), ext=fall_at(M))
    r.step(120)
    done = [rec.cycle for rec in r.recs if rec.complete[0]]
    assert len(done) == 1, "the pending edge must satisfy exactly one WAIT"
    assert r.recs[-1].evf[0] == 0b0001


def test_EV04_latched_cleared_by_evclr():
    M = 10
    src = "LDI r3, 0\n" * 12 + "LDI r0, 1\n MTS EVCLR, r0\n WAIT ev0\n" + HANG
    r = rig(src, evcfg({"kind": FALL, "pin": 1, "latched": True}), ext=fall_at(M))
    r.step(120)
    assert not any(rec.complete[0] for rec in r.recs), "EVCLR did not clear the pending edge"


def test_EV04_latched_cleared_by_own_trap_only():
    """ev0 and ev1 latch the same edge; ev0 traps. ev0's pending is cleared,
    ev1's is not: a WAIT ev1 in the handler completes at once, WAIT ev0 does not."""
    src = "start: LDI r3, 0\n JMP AL, start\nh: WAIT ev1\n WAIT ev0\n" + HANG
    img = link_threads([src, HANG])
    t0 = evcfg({"kind": FALL, "pin": 1, "latched": True, "trap": True,
                "vector": img.symbols["t0.h"]},
               {"kind": FALL, "pin": 1, "latched": True})
    r = rig(src, t0, ext=fall_at(20))
    r.step(120)
    done = [rec.cycle for rec in r.recs if rec.complete[0]]
    assert len(done) == 1
    assert r.at(done[0]).evf[0] == 0b0010


@pytest.mark.parametrize("seed", [11, 12, 13])
def test_EV05_no_lost_edge(seed):
    """Random falling edges, at least 14 cycles apart: every one is counted."""
    rnd = random.Random(seed)
    falls, c = [], 20
    for _ in range(25):
        c += rnd.randrange(14, 30)
        falls.append(c)
    lows = set()
    for f in falls:
        lows.update(range(f, f + 5))

    src = "loop: WAIT ev0\n ADDI r0, 1\n JMP AL, loop\n"
    r = rig(src, evcfg({"kind": FALL, "pin": 1, "latched": True}),
            ext=lambda cy: [0 if (p == 1 and cy in lows) else 1 for p in range(8)])
    r.step(falls[-1] + 40)
    assert r.chip.core.threads[0].regs[0] == len(falls)


def test_EV05_evclr_same_cycle_as_edge_keeps_it():
    """EVCLR accepted in the cycle the edge is visible: clear first, then set."""
    src = "LDI r3, 0\n" * 6 + "LDI r0, 1\n MTS EVCLR, r0\n WAIT ev0\n" + HANG
    probe = rig(src, evcfg({"kind": FALL, "pin": 1, "latched": True}))
    probe.step(60)
    acc = next(rec.cycle for rec in probe.recs
               if rec.accepted[0] is not None and rec.accepted[0].kind == "evclr")
    r = rig(src, evcfg({"kind": FALL, "pin": 1, "latched": True}), ext=fall_at(acc - 2))
    r.step(60)
    assert any(rec.complete[0] for rec in r.recs), "edge lost to a same-cycle EVCLR"


# ---------------------------------------------------------------------------
# EV-06, CON-09: traps
# ---------------------------------------------------------------------------


def _trap_prog():
    src = "start: SET lp0=1\n loop: LDI r3, 0\n JMP AL, loop\nh1: LDI r2, 1\n" + HANG + \
          "h2: LDI r2, 2\n hang2: JMP AL, hang2\nhm: LDI r2, 3\n hang3: JMP AL, hang3\n"
    return src, link_threads([src, HANG])


def test_EV06_priority_lower_index_wins():
    src, img = _trap_prog()
    t0 = evcfg({"kind": RISE, "pin": 2},
               {"kind": FALL, "pin": 1, "trap": True, "vector": img.symbols["t0.h1"]},
               {"kind": FALL, "pin": 1, "trap": True, "vector": img.symbols["t0.h2"]})
    r = rig(src, t0, ext=fall_at(30))
    r.step(60)
    assert r.chip.core.threads[0].regs[2] == 1
    assert r.chip.core.threads[0].evf == 0b0010


def test_EV06_event_beats_miss_same_cycle():
    src, img = _trap_prog()
    src2 = "start: SET.T lp0=1\n loop: LDI r3, 0\n JMP AL, loop\nh1: LDI r2, 1\n" + HANG + \
           "hm: LDI r2, 3\n hang3: JMP AL, hang3\n"
    img = link_threads([src2, HANG])
    cfg = lambda: evcfg({"kind": FALL, "pin": 1, "trap": True, "vector": img.symbols["t0.h1"]},
                        miss_policy=MissPolicy.TRAP, miss_vector=img.symbols["t0.hm"], per=10.0)
    probe = rig(src2, cfg())
    probe.step(60)
    v = next(rec.cycle for rec in probe.recs if rec.miss[0])
    assert probe.chip.core.threads[0].regs[2] == 3, "precondition: MISS trap alone"
    r = rig(src2, cfg(), ext=fall_at(v - 2))
    r.step(60)
    assert r.at(v).miss[0], "MISS is still flagged"
    assert r.chip.core.threads[0].regs[2] == 1, "event trap must win"


@pytest.mark.parametrize("dm", [0, 1])
def test_CON09_trap_bound(dm):
    """Cause visible in v: pins idle with action cycle v+1; handler X by v+4."""
    src, img = _trap_prog()
    t0 = evcfg({"kind": FALL, "pin": 1, "trap": True, "vector": img.symbols["t0.h1"]})
    M = 30 + dm
    v = M + 2
    r = rig(src, t0, ext=fall_at(M))
    r.step(60)
    assert r.at(v).pad_out[0] == 1, "pins changed before v+1"
    assert r.at(v + 1).pad_out[0] == 0, "pins not idle with action cycle v+1"
    hx = first_x_at(r, img.symbols["t0.h1"], after=v)
    assert hx is not None and hx <= v + 4
    # nothing of the interrupted loop runs after the redirect
    assert not any(rec.slot == 0 and rec.pc[0] in (1, 2) for rec in r.recs if rec.cycle > v + 1)


def test_CON09_trap_wakes_waiting_thread():
    src = "start: SET lp0=1\n WAIT 0, idle\n" + HANG + "h: LDI r2, 7\n hang2: JMP AL, hang2\n"
    img = link_threads([src, HANG])
    t0 = evcfg({"kind": FALL, "pin": 1, "trap": True, "vector": img.symbols["t0.h"]})
    r = rig(src, t0, ext=fall_at(40))
    r.step(70)
    hx = first_x_at(r, img.symbols["t0.h"], after=42)
    assert hx is not None and hx <= 42 + 4
    assert r.chip.core.threads[0].regs[2] == 7


# ---------------------------------------------------------------------------
# CON-08: wake bound
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("dm", [0, 1])
@pytest.mark.parametrize("t", [0, 1])
def test_CON08_wake_bound(dm, t):
    """Both threads running; the waiting one executes its next instruction in
    its first slot after v, which is at most v+2."""
    waiter = "WAIT ev0\n LDI r2, 9\n" + HANG
    busy = "loop: LDI r3, 0\n JMP AL, loop\n"
    ev = {"kind": FALL, "pin": 1}
    pa = pins((0, PP, 0), (1, IN, 1), (2, IN, 1), (3, PP, 1))
    pb = pins((4, PP, 0), (1, IN, 1), (6, IN, 1), (7, PP, 1))
    cfg_w = lane0(pins=pa if t == 0 else pb, events=[ev, NOEV, NOEV, NOEV])
    cfg_b = lane0(pins=pb if t == 0 else pa, events=[NOEV] * 4)
    srcs = (waiter, busy) if t == 0 else (busy, waiter)
    cfgs = (cfg_w, cfg_b) if t == 0 else (cfg_b, cfg_w)
    M = 40 + dm
    v = M + 2
    r = rig(srcs[0], cfgs[0], srcs[1], cfgs[1], enable=(True, True), ext=fall_at(M))
    r.step(80)
    assert r.at(v).complete[t]
    nxt = first_x_at(r, 1 if t == 0 else r.img.symbols["t1_start"] + 1, t=t, after=v - 1)
    want = v + 1 if (v + 1) % 2 == t else v + 2
    assert nxt == want, (v, nxt)


# ---------------------------------------------------------------------------
# EV-07: enable edge
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", [LOW, HIGH])
def test_EV06_level_trap_rejected_at_enable(kind):
    """0.2.4: a trap on a level kind is rejected at enable with ERR.CFG."""
    src = "SET lp0=1\n" + HANG
    r = rig(src, evcfg(NOEV, {"kind": kind, "pin": 1, "trap": True, "vector": 0}))
    r.step(10)
    assert r.recs[-1].cfg_err[0] and not r.recs[-1].enable_r[0]
    assert not any(rec.slot == 0 for rec in r.recs)


def test_EV07_enable_edge_suppresses_pin_traps_one_cycle():
    """The first-cycle suppression is seen with a qualified edge whose qualifier
    is already high and whose pin was high in the cycle before."""
    src = "start: LDI r3, 0\n JMP AL, start\nh: LDI r2, 1\n" + HANG
    img = link_threads([src, HANG])
    t0 = evcfg({"kind": FALL, "pin": 1, "trap": True, "vector": img.symbols["t0.h"]})
    # pad 1 falls so that the fall is visible exactly in the lane's first cycle
    r = rig(src, t0, ext=lambda c: [0 if (p == 1 and c >= 9) else 1 for p in range(8)])
    r.chip.enable = [False, False]
    r.step(10)
    r.chip.enable = [True, False]
    e = r.chip.cycle
    r.step(10)
    # fall visible in e+1 (the lane's first cycle): suppressed, and not seen later
    assert first_log(r, "trap") is None


def test_EV07_host_traps_not_suppressed():
    src = "start: LDI r3, 0\n JMP AL, start\nh: LDI r2, 1\n" + HANG
    img = link_threads([src, HANG])
    t0 = evcfg({"kind": HDATA, "trap": True, "vector": img.symbols["t0.h"]})
    r = rig(src, t0)
    r.chip.enable = [False, False]
    r.chip.host_push(0, 0x42)
    r.step(2)
    r.chip.enable = [True, False]
    e = r.chip.cycle
    r.step(10)
    assert first_log(r, "trap") == e + 1


def test_EV07_edge_history_and_pending_from_enable():
    """A fall that happened before the enable is neither an edge nor pending."""
    src = "WAIT ev0\n" + HANG
    r = rig(src, evcfg({"kind": FALL, "pin": 1, "latched": True}),
            ext=lambda c: [0 if (p == 1 and c >= 3) else 1 for p in range(8)])
    r.chip.enable = [False, False]
    r.step(10)
    r.chip.enable = [True, False]
    r.step(40)
    assert not any(rec.complete[0] for rec in r.recs)


# ---------------------------------------------------------------------------
# EV-08, EV-09
# ---------------------------------------------------------------------------


def test_EV08_evf_is_mask_and_visible():
    """Two events visible in the same cycle, WAIT masks only one: EVF has only it."""
    src = "WAIT ev1\n" + HANG
    r = rig(src, evcfg({"kind": FALL, "pin": 1}, {"kind": LOW, "pin": 1}), ext=fall_at(30))
    r.step(60)
    assert r.recs[-1].evf[0] == 0b0010
    assert r.chip.core.threads[0].evf == 0b0010


def test_EV09_host_events_own_fifo():
    src = "WAIT ev0\n" + HANG
    r = rig(src, evcfg({"kind": HDATA}))
    r.step(10)
    r.chip.host_push(1, 0x11)
    r.step(20)
    assert not any(rec.complete[0] for rec in r.recs), "T1's FIFO woke T0"
    r.chip.host_push(0, 0x22)
    r.step(10)
    assert any(rec.complete[0] for rec in r.recs)


# ---------------------------------------------------------------------------
# LANE-01
# ---------------------------------------------------------------------------


def test_LANE01_lanes_independent():
    """Identical programs on both lanes; only T0's trap pin moves. T1's pads are
    the same cycle by cycle as in a run where nothing traps."""
    prog = "loop: SET.T lp0=1\n SET.T lp0=0\n JMP AL, loop\nh: WAIT 0, idle\n" + HANG
    img = link_threads([prog, prog])

    def cfg(base, vec):
        return lane0(per=3.0, phase=1,
                     pins=pins((base, PP, 0), (base + 1, IN, 1), (base + 2, IN, 1), (base + 3, PP, 1)),
                     events=[{"kind": FALL, "pin": 1, "trap": True, "vector": vec}, NOEV, NOEV, NOEV])

    a = rig(prog, cfg(0, img.symbols["t0.h"]), prog, cfg(4, img.symbols["t1.h"]),
            enable=(True, True), ext=fall_at(40))
    b = rig(prog, cfg(0, img.symbols["t0.h"]), prog, cfg(4, img.symbols["t1.h"]),
            enable=(True, True))
    a.step(120)
    b.step(120)
    assert first_log(a, "trap", 0) is not None, "precondition: T0 trapped"
    assert first_log(a, "trap", 1) is None
    for x, y in zip(a.recs, b.recs):
        assert x.pad_out[4:] == y.pad_out[4:] and x.pad_oe[4:] == y.pad_oe[4:], x.cycle


# --- added after the G0-4 mutation re-run --------------------------------------


@pytest.mark.parametrize("kind", [RISE, FALL])
def test_EV02_edge_kind_is_not_a_level(kind):
    """An edge event does not fire while the pin merely sits at the level the
    edge would produce; it fires once, in the cycle the edge is visible."""
    M = 40
    to = 1 if kind == RISE else 0  # the level the edge ends at
    # held at that level from the start: no edge, no completion
    r = rig("WAIT ev0\n" + HANG, evcfg({"kind": kind, "pin": 1}),
            ext=lambda c: [to if p == 1 else 1 for p in range(8)])
    r.step(60)
    assert not any(rec.complete[0] for rec in r.recs), "level mistaken for an edge"
    # the edge itself, given in M, is visible in M+2
    r = rig("WAIT ev0\n" + HANG, evcfg({"kind": kind, "pin": 1}),
            ext=lambda c: [((1 - to) if c < M else to) if p == 1 else 1 for p in range(8)])
    r.step(60)
    assert [rec.cycle for rec in r.recs if rec.complete[0]] == [M + 2]


@pytest.mark.parametrize("qual,fires", [(1, True), (0, False)])
def test_EV02_qualified_fall_needs_qualifier_high(qual, fires):
    """Kind 4: a fall on `pin` counts only while the qualifier pin is high."""
    M = 40
    ext = lambda c: [(0 if c >= M else 1) if p == 1 else (qual if p == 2 else 1) for p in range(8)]
    r = rig("WAIT ev0\n" + HANG, evcfg({"kind": 4, "pin": 1, "qual_pin": 2}), ext=ext)
    r.step(60)
    done = [rec.cycle for rec in r.recs if rec.complete[0]]
    assert done == ([M + 2] if fires else [])


def test_EV05_trap_and_wait_same_cycle_lose_no_edge():
    """G1-Q2 (G1-5 formal finding): ev0 (latched) completes a WAIT in the same
    cycle in which ev1 traps. The trap wins and clears only its own flag, so
    ev0's edge stays pending: the handler's WAIT ev0 completes at once."""
    src = "start: WAIT ev0\n JMP AL, start\nh: WAIT ev0\n LDI r2, 7\n" + HANG
    img = link_threads([src, HANG])
    t0 = evcfg({"kind": FALL, "pin": 1, "latched": True},
               {"kind": FALL, "pin": 2, "trap": True, "vector": img.symbols["t0.h"]})
    M = 30
    r = rig(src, t0, ext=lambda c: [0 if (p in (1, 2) and c >= M) else 1 for p in range(8)])
    r.step(120)
    assert r.chip.core.threads[0].regs[2] == 7, "handler's WAIT ev0 must see the edge"
