"""G0-4b: OE gate (PIN-08), SMP_DLY (ENG-11), DRV_DLY (ENG-12, Q-17), CLK_FOLLOW
(TMR-11), requirements 0.2.4. Conventions as in test_lane_timer_queue.py
(ISS-07): pads after step(c) are the pads during c+1; a level given to
step(M) is visible from M+2.
"""

from __future__ import annotations

import math
import pytest

from tick.isa import MissPolicy, TickSource

from lanerig import HANG, IN, OD, PP, lane0, pins, rig

DOUT, DIN, CLK = 0, 1, 2


def bits(byte, n=8):
    return [int(b) for b in f"{byte:0{n}b}"]


# ---------------------------------------------------------------------------
# PIN-08
# ---------------------------------------------------------------------------


def test_PIN08_oe_gate_follows_level_event():
    """MISO (lp0) driven 1, OE gated by 'CS (lp1) low': on at CS fall + 3 at the pad."""
    t0 = lane0(pins=pins((0, PP, 1), (1, IN, 1), (2, PP, 0), (3, PP, 0)),
               events=[{"kind": 0, "pin": 1}, {"kind": 1, "pin": 3}, {"kind": 1, "pin": 3},
                       {"kind": 1, "pin": 3}],
               oe_gate_mask=0b0001, oe_gate_ev=0)
    lo, hi = 30, 60
    r = rig("SET lp0=1\n" + HANG, t0,
            ext=lambda c: [0 if (p == 1 and lo <= c < hi) else 1 for p in range(8)])
    r.step(90)
    # level low in lo is visible in lo+2: gate opens with action cycle lo+2
    assert not r.at(lo + 1).pad_oe[0] and r.at(lo + 2).pad_oe[0]
    assert r.at(lo + 2).pad_out[0] == 1
    assert r.at(hi + 1).pad_oe[0] and not r.at(hi + 2).pad_oe[0]
    assert r.at(lo + 2).pad_oe[2], "ungated pins are not affected"
    assert all(r.at(c).pad_oe[2] for c in range(5, 89))


def test_PIN08_reject_edge_event():
    t0 = lane0(events=[{"kind": 3, "pin": 1}], oe_gate_mask=1, oe_gate_ev=0)
    r = rig("SET lp0=1\n" + HANG, t0)
    r.step(10)
    assert r.recs[-1].cfg_err[0] and not r.recs[-1].enable_r[0]


# ---------------------------------------------------------------------------
# ENG-11
# ---------------------------------------------------------------------------


def _in_job(d, word=0b1011001110, n=10, per=20.0, clk_en=False):
    cfg = lambda: lane0(per=per, phase=4, clk_en=clk_en, dout_lp=0, din_lp=1, clk_lp=2,
                        smp_dly=d, pins=pins((0, PP, 1), (1, IN, 1), (2, PP, 0), (3, PP, 0)))
    src = f"XFER {n}, in\n" + HANG
    probe = rig(src, cfg())
    probe.step(math.ceil(per) * (2 * n + 4) + 20)
    t = probe.ticks()
    sample_ticks = (t[: 2 * n][0::2] if clk_en else t[:n])
    want = bits(word, n)
    # Bit k is on DIN for exactly one cycle, so it is visible only in s_k + d.
    on = {s + d - 2: want[k] for k, s in enumerate(sample_ticks)}

    def ext(c):
        e = [1] * 8
        e[DIN] = on[c] if c in on else (1 - want[0])
        if c not in on:
            k = next((k for k, s in enumerate(sample_ticks) if s + d - 2 > c), None)
            e[DIN] = 1 - want[k] if k is not None else 1
        return e

    r = rig(src, cfg(), ext=ext)
    r.step(math.ceil(per) * (2 * n + 4) + 20)
    return r, sample_ticks, word


@pytest.mark.parametrize("d", [0, 1, 3, 4, 15])
def test_ENG11_sample_delay_each_value(d):
    r, s, word = _in_job(d)
    assert r.recs[-1].result_valid[0]
    assert r.recs[-1].result[0] == word
    done = next(rec.cycle for rec in r.recs if rec.result_valid[0])
    assert done == s[-1] + d, "result registered with the last (delayed) sample"


@pytest.mark.parametrize("per,d,clk_en", [(4.0, 4, False), (4.0, 8, True), (2.5, 5, True), (2.75, 5, True)])
def test_ENG11_delay_reaching_next_sample_tick(per, d, clk_en):
    """req 0.2.6: the largest legal delay lands on the next sample tick and is
    taken before that tick's own sample."""
    r, s, word = _in_job(d, word=0x5A, n=8, per=per, clk_en=clk_en)
    assert r.recs[-1].result_valid[0] and r.recs[-1].result[0] == 0x5A


def test_ENG11_sample_delay_engine_clock():
    r, s, word = _in_job(3, word=0xA5, n=8, per=10.0, clk_en=True)
    assert r.recs[-1].result[0] == 0xA5


@pytest.mark.parametrize("per,d,ok", [(4.0, 4, True), (4.0, 5, False), (4.5, 5, False), (16.0, 15, True), (3.0, 4, False)])
def test_ENG11_reject_delay_ge_spacing(per, d, ok):
    r = rig("SET lp3=1\n" + HANG, lane0(per=per, smp_dly=d))
    r.step(10)
    assert r.recs[-1].cfg_err[0] is (not ok)
    assert r.recs[-1].enable_r[0] is ok


# ---------------------------------------------------------------------------
# ENG-12, Q-17
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("d", [0, 3])
def test_ENG12_drive_delay_data_only(d):
    """CPHA 0 out job: the next bit is driven DRV_DLY after the trailing tick;
    clock edges stay on the ticks."""
    t0 = lane0(per=10.0, phase=2, clk_en=True, cpha=False, cpol=False, drv_dly=d,
               dout_lp=0, din_lp=1, clk_lp=2,
               pins=pins((0, PP, 1), (1, IN, 1), (2, PP, 0), (3, PP, 0)))
    r = rig("LDI r0, 0x55\n XFER r0, 8, out\n" + HANG, t0)
    r.step(200)
    t = r.ticks()[:16]
    lead, trail = t[0::2], t[1::2]
    want = bits(0x55)
    for i in range(8):
        assert r.at(lead[i]).pad_out[CLK] == 1 and r.at(lead[i] - 1).pad_out[CLK] == 0
        assert r.at(trail[i]).pad_out[CLK] == 0 and r.at(trail[i] - 1).pad_out[CLK] == 1
    for i in range(7):
        a = trail[i] + d
        assert r.at(a).pad_out[DOUT] == want[i + 1], (i, "next bit not at trail + DRV_DLY")
        assert r.at(a - 1).pad_out[DOUT] == want[i], (i, "next bit driven early")
    # the first bit (activation, not caused by a tick) is not delayed
    a0 = r.timed_accepts()[0]
    assert r.at(a0).pad_out[DOUT] == want[0]


@pytest.mark.parametrize("per,d,ok", [(8.0, 8, True), (8.0, 9, False)])
def test_ENG12_reject_delay_ge_spacing(per, d, ok):
    r = rig("SET lp3=1\n" + HANG, lane0(per=per, drv_dly=d))
    r.step(10)
    assert r.recs[-1].enable_r[0] is ok


SCL, SDA = 2, 0


def _target_cfg(**kw):
    d = {
        "per": 8.0, "phase": 0, "clk_en": True, "cpol": True, "cpha": True,
        "tick_source": TickSource.PIN_EDGE, "dout_lp": 0, "din_lp": 1, "clk_lp": 2,
        "miss_policy": MissPolicy.STRETCH,
        "pins": pins((SDA, OD, 1), (1, IN, 1), (SCL, OD, 1), (3, IN, 1)),
        "events": [{"kind": 6}, {"kind": 1, "pin": 3}, {"kind": 1, "pin": 3}, {"kind": 1, "pin": 3}],
    }
    d.update(kw)
    return d


def _controller(start, half=6):
    def ext(c):
        e = [1] * 8
        e[SCL] = 1 if c < start else (0 if ((c - start) // half) % 2 == 0 else 1)
        return e
    return ext


def _pulls(rec, p):
    return bool(rec.pad_oe[p] and rec.pad_out[p] == 0)


@pytest.mark.parametrize("d", [0, 4])
def test_Q17_data_before_clk_release_by_drv_dly(d):
    src = "LDI r0, 0xFF\n XFER r0, 1, out\n PULL r1\n XFER r1, 1, out\n" + HANG
    r = rig(src, _target_cfg(drv_dly=d), ext=_controller(20))
    r.run_until(lambda x: _pulls(x, SCL))
    r.step(20)
    r.chip.host_push(0, 0x00)
    rec = r.run_until(lambda x: x.accepted[0] is not None and x.accepted[0].kind == "xfer", limit=40)
    a = rec.cycle
    r.step(d + 2)
    assert _pulls(r.at(a), SDA), "data (0) driven in the activation cycle"
    for c in range(a, a + d):
        assert _pulls(r.at(c), SCL), (c, "SCL released before DRV_DLY")
    assert not _pulls(r.at(a + d), SCL), "SCL not released at activation + DRV_DLY"


@pytest.mark.parametrize("d", [4, 8])
def test_Q17_late_job_keeps_drv_dly_after_its_tick(d):
    """req 0.2.7: a job that becomes active at or just after the tick it missed
    drives its data no earlier than that tick + DRV_DLY, and CLK_LP is held
    until DRV_DLY after the data. Swept over the job's arrival time."""
    src = "LDI r0, 0xFF\n XFER r0, 1, out\n PULL r1\n XFER r1, 1, out\n" + HANG
    probe = rig(src, _target_cfg(drv_dly=d), ext=_controller(20))
    probe.step(120)
    log = [tr["lane_events"][0] for tr in probe.chip.trace]
    T = next(c for c, l in enumerate(log) if "stretch" in l)
    late_cases = 0
    for push in range(T - 8, T + 4):
        r = rig(src, _target_cfg(drv_dly=d), ext=_controller(20))
        r.step(push)
        r.chip.host_push(0, 0x00)
        r.step(T + 3 * d + 30 - push)
        lg = [tr["lane_events"][0] for tr in r.chip.trace]
        a = next(c for c in range(T - 10, len(lg)) if "stretch_end" in lg[c] or
                 (r.chip.trace[c]["accepted"][0] is not None and r.chip.trace[c]["accepted"][0].kind == "xfer"))
        late_cases += a <= T + d
        sda_on = next(c for c in range(T - 10, T + 3 * d + 20) if _pulls(r.at(c), SDA))
        assert sda_on >= T + d, (push, T, sda_on, "data earlier than missed tick + DRV_DLY")
        if any(_pulls(r.at(c), SCL) for c in range(T, sda_on + 1)):
            rel = next(c for c in range(sda_on, sda_on + 3 * d + 20) if not _pulls(r.at(c), SCL))
            assert rel >= sda_on + d, (push, sda_on, rel, "SCL released less than DRV_DLY after data")
    assert late_cases >= 2, "the sweep did not hit a job arriving within DRV_DLY of its tick"


# ---------------------------------------------------------------------------
# TMR-11
# ---------------------------------------------------------------------------


class SlowBus:
    """Open-drain SCL with a pull-up that needs `n` cycles after release, plus an
    optional target that holds SCL low for `hold` extra cycles after the k-th
    release. pad level during cycle c from the chip's pads during c."""

    def __init__(self, n, hold=0, hold_at=None):
        self.n, self.hold, self.hold_at = n, hold, hold_at
        self.released_since = None
        self.releases = 0
        self.rises = []

    def level(self, c, chip_pulls):
        if chip_pulls:
            self.released_since = None
            return 0
        if self.released_since is None:
            self.released_since = c
            self.releases += 1
        extra = self.hold if self.releases == self.hold_at else 0
        lvl = 1 if c - self.released_since >= self.n + extra else 0
        if lvl and (not self.rises or self.rises[-1][1] != self.released_since):
            self.rises.append((c, self.released_since))
        return lvl


def _follow_rig(n, hold=0, hold_at=None, per=10.0):
    t0 = lane0(per=per, phase=2, clk_en=True, cpol=True, cpha=True, clk_follow=True,
               dout_lp=0, din_lp=1, clk_lp=2,
               pins=pins((SDA, OD, 1), (1, IN, 1), (SCL, OD, 1), (3, PP, 0)))
    r = rig("LDI r0, 0xA5\n XFER r0, 8, out\n" + HANG, t0)
    bus = SlowBus(n, hold, hold_at)
    seen = {}

    def ext(c):
        e = [1] * 8
        pulls = bool(r.chip.pad_oe[SCL] and r.chip.pad_out[SCL] == 0)
        e[SCL] = bus.level(c, pulls)
        seen[c] = e[SCL]
        return e

    r.ext = ext
    r.step(400)
    return r, bus, seen


@pytest.mark.parametrize("n", [0, 1, 7, 30])
def test_TMR11_clk_follow_slow_rise(n):
    r, bus, seen = _follow_rig(n)
    t = r.ticks()[:16]
    lead, trail = t[0::2], t[1::2]
    for i in range(7):
        # SCL released on trail[i]; first high pad cycle R_pad, visible R_pad+2;
        # the next (leading) tick is PER after the visible rise.
        rise = next(c for c in range(trail[i] + 1, lead[i + 1]) if seen[c] == 1)
        assert lead[i + 1] == rise + 2 + 10, (i, n, rise, lead[i + 1])
    assert not any(rec.miss[0] for rec in r.recs if rec.cycle <= trail[7])


def test_TMR11_clk_follow_target_stretch():
    """A target holds SCL low 25 extra cycles after the 3rd release (the idle
    level before the job is release 1, so this is the release after trail[1])."""
    r, bus, seen = _follow_rig(1, hold=25, hold_at=3)
    t = r.ticks()[:16]
    lead, trail = t[0::2], t[1::2]
    gaps = [lead[i + 1] - trail[i] for i in range(7)]
    assert gaps[1] == gaps[0] + 25
    assert gaps[0] == gaps[2] == gaps[3] == gaps[4]
    assert [r.at(x).pad_out[SDA] if r.at(x).pad_oe[SDA] else 1 for x in lead] == bits(0xA5)


def test_TMR11_sample_at_visible_rise():
    """XFER in with follow: each bit is sampled at the visible rise (+SMP_DLY 0)."""
    word = 0x96
    t0 = lambda: lane0(per=10.0, phase=2, clk_en=True, cpol=True, cpha=True, clk_follow=True,
                       dout_lp=0, din_lp=1, clk_lp=2,
                       pins=pins((SDA, OD, 1), (1, IN, 1), (SCL, OD, 1), (3, PP, 0)))
    src = "XFER 8, in\n" + HANG

    def run(din):
        r = rig(src, t0())
        bus = SlowBus(5)
        seen = {}

        def ext(c):
            e = [1] * 8
            pulls = bool(r.chip.pad_oe[SCL] and r.chip.pad_out[SCL] == 0)
            e[SCL] = bus.level(c, pulls)
            seen[c] = e[SCL]
            e[DIN] = din(c)
            return e

        r.ext = ext
        r.step(400)
        return r, seen

    probe, seen = run(lambda c: 1)
    t = probe.ticks()[:16]
    trail = t[1::2]
    rises = [next(c for c in range(x + 1, x + 40) if seen[c] == 1) for x in trail]
    want = bits(word)
    on = {rp: want[k] for k, rp in enumerate(rises)}  # pad cycle seen 2 later

    r, _ = run(lambda c: on.get(c, 1 - want[0]) if c in on else 0 if c < 5 else
               1 - next((want[k] for k, rp in enumerate(rises) if rp > c), 1))
    assert r.recs[-1].result[0] == word


@pytest.mark.parametrize("per", [10.5, 10.25])
def test_TMR11_clk_follow_restarts_interval_at_rise(per):
    """The interval after the visible rise starts from zero: any fractional
    remainder of the accumulator is dropped, so each leading tick is exactly
    ceil(PER) cycles after the visible rise."""
    r, bus, seen = _follow_rig(3, per=per)
    t = r.ticks()[:16]
    lead, trail = t[0::2], t[1::2]
    for i in range(7):
        rise = next(c for c in range(trail[i] + 1, lead[i + 1]) if seen[c] == 1)
        assert lead[i + 1] == rise + 2 + math.ceil(per), (i, per, rise, lead[i + 1])


# req 0.2.6 (G0-5 finding S1): a delay may reach the next sample (drive) tick;
# with the engine clock on those are two ticks apart.
@pytest.mark.parametrize("per,d,ok", [(2.0, 4, True), (2.0, 5, False), (4.0, 8, True), (4.0, 9, False),
                                      (2.5, 5, True), (2.5, 6, False), (2.75, 5, True), (2.75, 6, False)])
@pytest.mark.parametrize("which", ["smp_dly", "drv_dly"])
def test_ENG11_ENG12_limit_with_engine_clock(per, d, ok, which):
    r = rig("SET lp3=1\n" + HANG, lane0(per=per, clk_en=True, **{which: d}))
    r.step(10)
    assert r.recs[-1].cfg_err[0] is (not ok)
    assert r.recs[-1].enable_r[0] is ok
