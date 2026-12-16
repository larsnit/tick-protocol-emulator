"""G0-3a: lane timer and timed queue against requirements draft 0.2.3.

Written from the requirements, not from lane2.py. Conventions (ISS-07):

- ``step(c)`` simulates cycle ``c``; ``chip.trace[c]["tick"][t]`` is True when
  lane ``t`` has a tick *in* cycle ``c``.
- ``pad_out`` / ``pad_oe`` read after ``step(c)`` are the pads during ``c+1``.
  A drive with action cycle ``a`` is therefore first seen after ``step(a)``.
- A pad level given to ``step(M)`` is visible from cycle ``M+2`` (``M+3``
  filtered).
- The bus is resolved before every step from the pads the chip drives
  during that cycle (wired-AND for released / open-drain pins).

Every timing assertion checks the required cycle and that nothing happened
one cycle earlier.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable, Optional

import pytest

from tick.assembler import link_threads
from tick.isa import MissPolicy, PinMode, TickSource
from tick.iss2 import Chip, N_PINS

from conftest import make_cfg

HANG = "hang: JMP AL, hang\n"
PP = PinMode.PUSHPULL
OD = PinMode.OPENDRAIN
IN = PinMode.INPUT


def pins(*spec):
    """pins((phys, mode, idle[, filt]), ...) -> list of 4 logical-pin dicts."""
    out = []
    for s in spec:
        d = {"physical": s[0], "mode": s[1], "idle": s[2]}
        if len(s) > 3 and s[3]:
            d["glitch_filter"] = True
        out.append(d)
    return out


PP4 = pins((0, PP, 0), (1, PP, 0), (2, PP, 0), (3, PP, 0))


@dataclass
class Rec:
    cycle: int
    tick: list[bool]
    pad_out: list[int]  # after the step: pads during cycle+1
    pad_oe: list[int]
    level: list[int]  # resolved bus level given to this step
    miss: list[bool]
    running: list[bool]
    occupancy: list[int]
    credit: list[int]
    pending: list[bool]
    active: list[bool]
    inp: list[bool]
    complete: list[bool]
    evf: list[int]
    result_valid: list[bool]
    overrun: list[bool]
    accepted: list[object]
    slot: Optional[int]
    pc: list[int]


@dataclass
class Rig:
    chip: Chip
    img: object
    ext: Callable[[int], list[int]] = lambda c: [1] * N_PINS
    recs: list[Rec] = field(default_factory=list)
    hooks: dict[int, Callable[["Rig"], None]] = field(default_factory=dict)

    def bus(self, cycle: int) -> list[int]:
        e = self.ext(cycle)
        out, oe = self.chip.pad_out, self.chip.pad_oe
        return [((out[p] if oe[p] else 1) & e[p]) & 1 for p in range(N_PINS)]

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            c = self.chip.cycle
            if c in self.hooks:
                self.hooks[c](self)
            lvl = self.bus(c)
            self.chip.step(lvl)
            tr = self.chip.trace[-1]
            ln = self.chip.lanes
            self.recs.append(
                Rec(
                    cycle=c,
                    tick=list(tr["tick"]),
                    pad_out=list(self.chip.pad_out),
                    pad_oe=list(self.chip.pad_oe),
                    level=lvl,
                    miss=[x.miss for x in ln],
                    running=[x.timer.running for x in ln],
                    occupancy=[x.occupancy for x in ln],
                    credit=[x.credit for x in ln],
                    pending=[x.pending is not None for x in ln],
                    active=[x.active is not None for x in ln],
                    inp=[x.inp is not None for x in ln],
                    complete=[x.complete for x in ln],
                    evf=[x.evf for x in ln],
                    result_valid=[x.result_valid for x in ln],
                    overrun=[x.overrun for x in ln],
                    accepted=list(tr["accepted"]),
                    slot=tr["slot"],
                    pc=list(tr["pc"]),
                )
            )

    def run_until(self, pred: Callable[[Rec], bool], limit: int = 400) -> Rec:
        for _ in range(limit):
            self.step()
            if pred(self.recs[-1]):
                return self.recs[-1]
        pytest.fail("condition not reached")

    def at(self, cycle: int) -> Rec:
        r = self.recs[cycle - self.recs[0].cycle]
        assert r.cycle == cycle
        return r

    def ticks(self, t: int = 0) -> list[int]:
        return [r.cycle for r in self.recs if r.tick[t]]

    def timed_accepts(self, t: int = 0) -> list[int]:
        out = []
        for r in self.recs:
            a = r.accepted[t]
            if a is not None and getattr(a, "timed", False):
                out.append(r.cycle)
        return out


def rig(t0_src: str, t0: dict, t1_src: str = HANG, t1: Optional[dict] = None,
        enable=(True, False), ext=None) -> Rig:
    img = link_threads([t0_src, t1_src])
    cfg = make_cfg(
        t0=t0, t1=t1, start0=img.symbols["t0_start"], start1=img.symbols["t1_start"]
    )
    chip = Chip(img, cfg)
    chip.enable = list(enable)
    chip.run = True
    r = Rig(chip, img)
    if ext is not None:
        r.ext = ext
    return r


def lane0(**kw) -> dict:
    d = {"pins": PP4, "per": 8.0, "phase": 0}
    d.update(kw)
    return d


# ---------------------------------------------------------------------------
# Timer: CON-12, TMR-02, CON-10, TMR-04
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "per,phase,first",
    [(8.0, 0, 8), (8.0, 1, 1), (8.0, 5, 5), (3.0, 0, 3), (2.5, 0, 3), (1.0, 0, 1)],
)
def test_CON12_start_phase0_and_phaseN(per, phase, first):
    """Stopped timer, timed op accepted in a: tick 0 at a+PHASE, or a+PER (ceil) if PHASE=0."""
    r = rig("SET.T lp0=1\n" + HANG, lane0(per=per, phase=phase))
    r.step(40)
    a = r.timed_accepts()[0]
    ticks = r.ticks()
    assert ticks[0] == a + first, (a, ticks[:3])
    assert not any(r.at(c).tick[0] for c in range(r.recs[0].cycle, a + first))


@pytest.mark.parametrize("per", [2.5, 3.25, 7.9375, 5.0])
def test_TMR02_spacing_fractional_per(per):
    """Ticks are floor/ceil(PER) apart; tick N is within one cycle of a + (N+1)*PER."""
    src = "loop: SET.T lp0=1\n SET.T lp0=0\n JMP AL, loop\n"
    r = rig(src, lane0(per=per, phase=0))
    r.run_until(lambda rec: False if len(r.ticks()) < 205 else True, limit=3000)
    a = r.timed_accepts()[0]
    ticks = r.ticks()[:205]
    lo, hi = int(per), -(-int(per * 16) // 16)
    for x, y in zip(ticks, ticks[1:]):
        assert y - x in (lo, hi), (x, y)
    for n, tk in enumerate(ticks):
        assert abs(tk - (a + (n + 1) * per)) < 1.0, (n, tk, a)


def _rearm_rig(phase, per):
    # ev1: falling edge on lp1 (input, phys 1); pad 1 falls at cycle M.
    t0 = lane0(
        per=per,
        phase=phase,
        pins=pins((0, PP, 0), (1, IN, 1), (2, PP, 0), (3, PP, 0)),
        events=[{"kind": 6}, {"kind": 3, "pin": 1}, {"kind": 0, "pin": 1}, {"kind": 0, "pin": 1}],
    )
    src = "WAIT ev1, rearm\n SET.T lp0=1\n SET.T lp0=0\n SET.T lp0=1\n" + HANG
    M = 30
    r = rig(src, t0, ext=lambda c: [1, 0 if c >= M else 1] + [1] * 6)
    r.step(M + 60)
    return r, M + 2  # v: the cycle the edge is visible


@pytest.mark.parametrize("phase,per,first", [(3, 20.0, 3), (1, 20.0, 1), (0, 6.0, 6)])
def test_CON10_rearm_in_v(phase, per, first):
    """WAIT ev, rearm: the timer restarts in v, so tick 0 is at v+PHASE (or v+PER)."""
    r, v = _rearm_rig(phase, per)
    ticks = r.ticks()
    assert ticks, "no tick after re-arm"
    assert ticks[0] == v + first, (v, ticks[:3])
    assert r.at(v).complete[0], "WAIT completion is registered in v (EV-08)"


def test_TMR04_no_stop_and_start_same_cycle():
    """TMR-04 is an assertion in the model: a start and a stop in one cycle must trip it."""
    from tick.lane2 import Timer, TimerCmd, TimerState

    with pytest.raises(AssertionError):
        Timer().compute(TimerState(), per_fp=128, phase=0,
                        cmd=TimerCmd(start=True, stop=True), count_ticks=True)


# ---------------------------------------------------------------------------
# Queue: CON-03, Q-04, Q-05, Q-06
# ---------------------------------------------------------------------------


def test_CON03_ticks_in_acceptance_order():
    """Four SET.T on four pins: tick k drives exactly the k-th pin, at that tick."""
    src = "SET.T lp0=1\n SET.T lp1=1\n SET.T lp2=1\n SET.T lp3=1\n" + HANG
    r = rig(src, lane0(per=6.0, phase=2))
    r.step(60)
    ticks = r.ticks()[:4]
    for k, tk in enumerate(ticks):
        before = r.at(tk - 1).pad_out[:4]
        after = r.at(tk).pad_out[:4]
        assert before == [1] * k + [0] * (4 - k), (k, before)
        assert after == [1] * (k + 1) + [0] * (3 - k), (k, after)


def test_CON03_never_tick_le_accept():
    """PER = 1: every cycle ticks. An op accepted in a acts on tick a+1, never on a."""
    src = "SET.T lp0=1\n LDI r3, 0\n LDI r3, 0\n LDI r3, 0\n SET.T lp1=1\n" + HANG
    r = rig(src, lane0(per=1.0, phase=0))
    r.step(30)
    a1, a2 = r.timed_accepts()[:2]
    assert r.at(a2).tick[0], "precondition: a tick in the acceptance cycle"
    assert r.at(a2).pad_out[1] == 0, "op acted on the tick of its own acceptance cycle"
    assert r.at(a2 + 1).pad_out[1] == 1


def test_Q04_no_lost_ticks():
    """With the queue kept fed, every tick changes the pin and MISS never sets."""
    src = "loop: SET.T lp0=1\n SET.T lp0=0\n JMP AL, loop\n"
    r = rig(src, lane0(per=8.0, phase=1))
    r.step(400)
    ticks = r.ticks()
    assert len(ticks) > 40
    for tk in ticks:
        assert r.at(tk).pad_out[0] != r.at(tk - 1).pad_out[0], tk
    assert not any(rec.miss[0] for rec in r.recs)


def test_Q05_no_gap_back_to_back_set():
    """Entries posted while one is active take consecutive ticks, no gap."""
    src = "SET.T lp0=1\n SET.T lp0=0\n SET.T lp0=1\n SET.T lp0=0\n SET.T lp0=1\n" + HANG
    r = rig(src, lane0(per=4.0, phase=1))
    r.step(60)
    ticks = r.ticks()[:5]
    vals = [r.at(tk).pad_out[0] for tk in ticks]
    assert vals == [1, 0, 1, 0, 1]
    assert not any(r.at(c).miss[0] for c in range(ticks[0], ticks[4] + 1))


def test_Q05_no_gap_back_to_back_xfer():
    """Two 8-bit out jobs, single-edge: 16 consecutive ticks carry 16 bits, MSB first."""
    src = "LDI r0, 0xA5\n LDI r1, 0x3C\n XFER r0, 8, out\n XFER r1, 8, out\n" + HANG
    r = rig(src, lane0(per=6.0, phase=1, dout_lp=0, din_lp=1, clk_lp=2))
    r.step(160)
    ticks = r.ticks()[:16]
    bits = [r.at(tk).pad_out[0] for tk in ticks]
    want = [int(b) for b in f"{0xA5:08b}{0x3C:08b}"]
    assert bits == want
    assert not any(r.at(c).miss[0] for c in range(ticks[0], ticks[15] + 1))


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_Q06_invariants(seed):
    """Random timed traffic on both lanes; check Q-01/Q-06 every cycle."""
    rnd = random.Random(seed)
    ops = ["SET.T lp0=1", "SET.T lp0=0", "SET lp1=1", "SET lp1=0", "LDI r0, 0x5A",
           "XFER r0, 3, out", "WAIT tick", "IN.T lp1", "LDI r3, 0"]

    def prog():
        lines = [rnd.choice(ops) for _ in range(40)]
        return "start: " + "\n ".join(lines) + "\n JMP AL, start\n"

    t = lambda base: {"per": rnd.choice([1.0, 2.0, 2.5, 3.0, 5.0]), "phase": rnd.randrange(4),
                      "pins": pins((base, PP, 0), (base + 1, PP, 0), (base + 2, PP, 0), (base + 3, IN, 1))}
    r = rig(prog(), t(0), prog(), t(4), enable=(True, True))
    r.step(1500)
    for rec in r.recs:
        for ln in range(2):
            if rec.pending[ln]:
                assert rec.active[ln], (rec.cycle, ln, "pending without active")
            if rec.inp[ln]:
                assert rec.credit[ln] == 0, (rec.cycle, ln, "input register full, credit not 0")
            assert rec.credit[ln] == 3 - rec.occupancy[ln], (rec.cycle, ln)


# ---------------------------------------------------------------------------
# MISS: CON-11, Q-07, Q-08
# ---------------------------------------------------------------------------


def test_CON11_miss_iff_running_and_dry():
    # (a) never started: no tick, no MISS.
    r = rig("LDI r0, 1\n" + HANG, lane0(per=2.0))
    r.step(80)
    assert not r.ticks() and not r.recs[-1].miss[0]
    # (b) one SET.T then nothing: tick 0 consumes it, tick 1 is the first dry one.
    r = rig("SET.T lp0=1\n" + HANG, lane0(per=5.0, phase=2))
    r.step(40)
    t0, t1 = r.ticks()[:2]
    assert not r.at(t1 - 1).miss[0]
    assert r.at(t1).miss[0]
    assert not r.at(t0).miss[0]


def test_Q07_flag_keeps_running():
    r = rig("SET.T lp0=1\n" + HANG, lane0(per=5.0, phase=2, miss_policy=MissPolicy.FLAG))
    r.step(60)
    ticks = r.ticks()
    assert len(ticks) >= 5, "FLAG must not stop the timer"
    assert r.recs[-1].pad_out[0] == 1, "FLAG must not touch the pins"


def test_Q07_trap_cancels_and_idles_in_v_plus_1():
    t0 = lane0(per=5.0, phase=2, miss_policy=MissPolicy.TRAP, miss_vector=0)
    src = "start: SET.T lp0=1\n SET lp1=1\n" + HANG
    img = link_threads([src, HANG])
    t0["miss_vector"] = img.symbols["t0.hang"]
    r = rig(src, t0)
    r.step(40)
    v = r.ticks()[1]
    assert r.at(v).miss[0]
    assert r.at(v).pad_out[:2] == [1, 1], "pins change before v+1"
    assert r.at(v + 1).pad_out[:2] == [0, 0], "pins not idle with action cycle v+1 (CON-09, PIN-07)"
    assert not r.at(v + 1).running[0] and r.at(v + 1).occupancy[0] == 0


def test_Q08_dry_point_no_engclk_default():
    """Engine clock off: DEFAULT is active on the first tick that finds no entry."""
    t0 = lane0(per=5.0, phase=2, miss_policy=MissPolicy.SEND_DEFAULT, default_byte=0x5A,
               dout_lp=0, din_lp=1, clk_lp=2)
    r = rig("SET.T lp0=0\n" + HANG, t0)
    r.step(80)
    ticks = r.ticks()
    dry = ticks[1]
    assert not r.at(dry - 1).miss[0] and r.at(dry).miss[0]
    bits = [r.at(tk).pad_out[0] for tk in ticks[1:9]]
    assert bits == [int(b) for b in f"{0x5A:08b}"]


def test_Q08_default_job_registers_no_result():
    t0 = lane0(per=4.0, phase=2, miss_policy=MissPolicy.SEND_DEFAULT, default_byte=0x5A,
               dout_lp=0, din_lp=1, clk_lp=2)
    r = rig("SET.T lp0=0\n" + HANG, t0)
    r.step(120)
    assert not any(rec.result_valid[0] for rec in r.recs)
    assert not any(rec.overrun[0] for rec in r.recs)


def _engclk(cpha, cpol=0, **kw):
    d = lane0(per=3.0, phase=1, clk_en=True, cpha=bool(cpha), cpol=bool(cpol),
              dout_lp=0, din_lp=1, clk_lp=2,
              pins=pins((0, PP, 1), (1, IN, 1), (2, PP, cpol), (3, PP, 0)))
    d.update(kw)
    return d


def test_Q08_dry_point_cpha0():
    """CPHA 0: the dry point is the trailing tick on which the job completes."""
    t0 = _engclk(0, miss_policy=MissPolicy.SEND_DEFAULT, default_byte=0x80)
    r = rig("LDI r0, 0x00\n XFER r0, 2, out\n" + HANG, t0)
    r.step(80)
    ticks = r.ticks()
    done = ticks[3]  # lead, trail, lead, trail
    assert not r.at(done - 1).miss[0]
    assert r.at(done).miss[0], "MISS not at the completing trailing tick"
    assert r.at(done - 1).pad_out[0] == 0
    assert r.at(done).pad_out[0] == 1, "default's first bit not driven at the dry point"


def test_Q08_dry_point_cpha1():
    """CPHA 1: the dry point is the next leading tick with no active entry."""
    t0 = _engclk(1, miss_policy=MissPolicy.SEND_DEFAULT, default_byte=0x80)
    r = rig("LDI r0, 0x00\n XFER r0, 2, out\n" + HANG, t0)
    r.step(80)
    ticks = r.ticks()
    done, lead = ticks[3], ticks[4]
    assert not r.at(done).miss[0], "CPHA 1 must not act on the completing trailing tick"
    assert not r.at(lead - 1).miss[0] and r.at(lead).miss[0]
    assert r.at(lead).pad_out[0] == 1, "default's first bit not driven at the leading tick"


# ---------------------------------------------------------------------------
# Stretch: Q-08, Q-17, PIN-09 (I2C-like target: pin clock, CPOL 1, CPHA 1, OD)
# ---------------------------------------------------------------------------

SCL, SDA = 2, 0  # physical pins of T0's CLK_LP and DOUT


def _target_cfg(**kw):
    d = {
        "per": 8.0, "phase": 0, "clk_en": True, "cpol": True, "cpha": True,
        "tick_source": TickSource.PIN_EDGE, "dout_lp": 0, "din_lp": 1, "clk_lp": 2,
        "miss_policy": MissPolicy.STRETCH,
        "pins": pins((SDA, OD, 1), (1, IN, 1), (SCL, OD, 1), (3, IN, 1)),
        "events": [{"kind": 6}, {"kind": 0, "pin": 3}, {"kind": 0, "pin": 3}, {"kind": 0, "pin": 3}],
    }
    d.update(kw)
    return d


def _controller(start: int, half: int = 6):
    """External clock on SCL: idle high, toggles every `half` cycles from `start`."""
    def ext(c):
        lvl = 1 if c < start else (0 if ((c - start) // half) % 2 == 0 else 1)
        e = [1] * N_PINS
        e[SCL] = lvl
        return e
    return ext


def _stretch_rig(src):
    return rig(src, _target_cfg(), ext=_controller(start=20))


def _pulls_scl(rec: Rec) -> bool:
    return bool(rec.pad_oe[SCL] and rec.pad_out[SCL] == 0)


@pytest.mark.parametrize("cpha", [1, 0])
def test_Q08_stretch_dry_point_never_while_high(cpha):
    """CPHA 1: dry point is the next leading tick (SCL fall), pull from there.
    CPHA 0: dry point is the completing trailing tick (SCL rise, visible high):
    MISS there, but SCL is pulled only from the next fall, never while high."""
    src = "LDI r0, 0xFF\n XFER r0, 1, out\n" + HANG
    r = rig(src, _target_cfg(cpha=bool(cpha)), ext=_controller(start=20))
    r.step(120)
    ticks = r.ticks()
    dry = ticks[2] if cpha else ticks[1]  # 1-bit job: fall (lead), rise (trail)
    assert not r.at(dry - 1).miss[0] and r.at(dry).miss[0]
    first = next(rec.cycle for rec in r.recs if _pulls_scl(rec))
    assert first == ticks[2], (first, ticks[:3])
    # The lane saw SCL low when it began pulling (level given 2 cycles earlier).
    assert r.at(first - 2).level[SCL] == 0
    assert all(_pulls_scl(rec) for rec in r.recs if rec.cycle >= first)


def test_Q17_stretch_ends_on_activation_not_tick():
    """While stretched no tick can come; activation alone must release SCL."""
    src = "LDI r0, 0xFF\n XFER r0, 1, out\n PULL r1\n XFER r1, 1, out\n" + HANG
    r = _stretch_rig(src)
    r.run_until(_pulls_scl)
    r.step(30)
    assert _pulls_scl(r.recs[-1])
    r.chip.host_push(0, 0x00)
    rec = r.run_until(lambda x: x.accepted[0] is not None and getattr(x.accepted[0], "kind", "") == "xfer",
                      limit=40)
    a = rec.cycle
    assert not _pulls_scl(r.at(a)), "SCL not released in the activation cycle"
    assert r.at(a).pad_oe[SDA] == 1 and r.at(a).pad_out[SDA] == 0, "data not driven first (Q-17)"
    assert not any(r.at(c).tick[0] for c in range(a - 30, a + 1)), "a tick happened while stretched"


def test_Q17_stretch_ends_on_stop():
    src = "LDI r0, 0xFF\n XFER r0, 1, out\n PULL r1\n WAIT ev1, idle\n" + HANG
    r = _stretch_rig(src)
    r.run_until(_pulls_scl)
    r.step(20)
    r.chip.host_push(0, 0x00)
    rec = r.run_until(lambda x: x.accepted[0] is not None and getattr(x.accepted[0], "kind", "") == "wait",
                      limit=40)
    a = rec.cycle
    assert _pulls_scl(r.at(a - 1))
    assert not _pulls_scl(r.at(a)), "stretch must end in the cycle the timer stops"


def test_Q17_stretch_ends_on_cancel():
    src = "LDI r0, 0xFF\n XFER r0, 1, out\n" + HANG
    r = _stretch_rig(src)
    r.run_until(_pulls_scl)
    r.step(10)
    d = r.chip.cycle
    r.chip.enable = [False, False]
    r.step(10)
    assert not _pulls_scl(r.at(d + 1)), "SCL still pulled after the disable cancel"
    assert not any(_pulls_scl(rec) for rec in r.recs if rec.cycle > d)


def test_PIN09_stretch_only_own_clk():
    """T0 stretches; T1's pads are identical to a run without T0."""
    t1src = "loop: SET.T lp0=1\n SET.T lp0=0\n JMP AL, loop\n"
    t1 = {"per": 3.0, "phase": 1, "pins": pins((4, PP, 0), (5, PP, 0), (6, OD, 1), (7, PP, 0))}
    t0src = "LDI r0, 0xFF\n XFER r0, 1, out\n" + HANG
    both = rig(t0src, _target_cfg(), t1src, t1, enable=(True, True), ext=_controller(start=20))
    only = rig(t0src, _target_cfg(), t1src, t1, enable=(False, True), ext=_controller(start=20))
    both.step(150)
    only.step(150)
    assert any(_pulls_scl(rec) for rec in both.recs), "precondition: T0 stretched"
    for a, b in zip(both.recs, only.recs):
        assert a.pad_out[4:] == b.pad_out[4:] and a.pad_oe[4:] == b.pad_oe[4:], a.cycle


# ---------------------------------------------------------------------------
# Tick-WAIT: Q-09
# ---------------------------------------------------------------------------


def _wait_cfg(**kw):
    d = lane0(per=40.0, phase=0, pins=pins((0, PP, 0), (1, IN, 1), (2, PP, 0), (3, PP, 0)),
              events=[{"kind": 6}, {"kind": 3, "pin": 1}, {"kind": 0, "pin": 3}, {"kind": 0, "pin": 3}])
    d.update(kw)
    return d


def test_Q09_tick_wait_event_first():
    """An event visible before the tick completes the tick-WAIT in v, EVF = event only."""
    M = 20
    r = rig("WAIT ev1|tick\n" + HANG, _wait_cfg(), ext=lambda c: [1, 0 if c >= M else 1] + [1] * 6)
    r.step(80)
    v = M + 2
    assert not r.at(v - 1).complete[0]
    assert r.at(v).complete[0]
    assert r.at(v).evf[0] == 0b00010
    assert r.at(v).occupancy[0] == 0, "entry not removed"


def test_Q09_tick_and_event_same_cycle():
    """Event visible in the tick cycle: both EVF bits, tick consumed, no MISS."""
    probe = rig("WAIT ev1|tick\n" + HANG, _wait_cfg(per=30.0))
    probe.step(60)
    tk = probe.ticks()[0]
    M = tk - 2
    r = rig("WAIT ev1|tick\n" + HANG, _wait_cfg(per=30.0),
            ext=lambda c: [1, 0 if c >= M else 1] + [1] * 6)
    r.step(60)
    assert r.ticks()[0] == tk
    assert r.at(tk).complete[0]
    assert r.at(tk).evf[0] == 0b10010
    assert not r.at(tk).miss[0]


# ---------------------------------------------------------------------------
# Cancel: Q-10
# ---------------------------------------------------------------------------


def _cancel_scenario():
    """Find a program whose second SET.T is accepted exactly in v+1 (v = MISS trap tick)."""
    for phase in (1, 2, 3, 4):
        for k in range(0, 8):
            src = "start: SET.T lp0=1\n" + "LDI r3, 0\n" * k + "SET.T lp1=1\n" + HANG
            img = link_threads([src, HANG])
            t0 = lane0(per=1.0, phase=phase, miss_policy=MissPolicy.TRAP,
                       miss_vector=img.symbols["t0.hang"])
            r = rig(src, t0)
            r.step(40)
            misses = [rec.cycle for rec in r.recs if rec.miss[0]]
            if not misses:
                continue
            v = misses[0]
            # The second SET.T (address 1+k) executes in X at cycle n -> accepted n+1.
            issue = [b.cycle for a, b in zip(r.recs, r.recs[1:])
                     if b.slot == 0 and a.pc[0] == 1 + k]
            if issue and issue[0] == v:
                return r, v
    pytest.fail("could not build an accept-in-v+1 scenario")


def test_Q10_cancel_beats_accept():
    r, v = _cancel_scenario()
    assert all(rec.pad_out[1] == 0 for rec in r.recs if rec.cycle > v), "cancelled SET.T acted"
    assert r.at(v + 1).occupancy[0] == 0


def test_Q10_cancelled_request_never_starts_timer():
    r, v = _cancel_scenario()
    assert not any(rec.running[0] for rec in r.recs if rec.cycle > v)
    assert not any(rec.tick[0] for rec in r.recs if rec.cycle > v + 1)


# ---------------------------------------------------------------------------
# Pin-edge tick: TMR-06
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rise", [False, True])
@pytest.mark.parametrize("filt", [False, True])
def test_TMR06_pin_tick_in_visible_cycle(rise, filt):
    M = 30
    start = 0 if rise else 1
    t0 = lane0(tick_source=TickSource.PIN_EDGE, tick_on_rise=rise, tick_pin=2,
               pins=pins((0, PP, 0), (1, IN, 1), (2, IN, 1, filt), (3, IN, 1)))
    r = rig("SET.T lp0=1\n" + HANG, t0,
            ext=lambda c: [1, 1, (1 - start) if c >= M else start] + [1] * 5)
    r.step(60)
    want = M + (3 if filt else 2)
    assert r.ticks() == [want]
    assert r.at(want).pad_out[0] == 1 and r.at(want - 1).pad_out[0] == 0
