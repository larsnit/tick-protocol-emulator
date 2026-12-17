"""G0-3b: bit engine (ENG-01..09) against requirements draft 0.2.3.

Written from the requirements. Pad conventions as in test_lane_timer_queue.py
(ISS-07): pads read after step(c) are the pads during c+1, so a drive with
action cycle a is seen after step(a); a level given to step(M) is visible in
M+2.
"""

from __future__ import annotations

import inspect
import re

import pytest

from tick.isa import TickSource

from lanerig import HANG, IN, OD, PP, Rig, lane0, pins, rig

DOUT, DIN, CLK = 0, 1, 2  # physical pins of T0's logical pins 0, 1, 2


def eng_cfg(cpol=0, cpha=0, clk_en=True, **kw):
    d = lane0(
        per=6.0, phase=2, clk_en=clk_en, cpol=bool(cpol), cpha=bool(cpha),
        dout_lp=0, din_lp=1, clk_lp=2, msb_first=True,
        pins=pins((DOUT, PP, 1), (DIN, IN, 1), (CLK, PP, cpol), (3, PP, 0)),
    )
    d.update(kw)
    return d


def bits_of(byte: int, n: int = 8) -> list[int]:
    return [int(b) for b in f"{byte:0{n}b}"]


def lead_trail(r: Rig, nbits: int = 8) -> tuple[list[int], list[int]]:
    """Leading and trailing tick cycles of the first job (the timer keeps
    ticking after the queue runs dry, so later ticks are not part of it)."""
    t = r.ticks()[: 2 * nbits]
    return t[0::2], t[1::2]


# ---------------------------------------------------------------------------
# ENG-04 / ENG-05: all four modes, bit by bit at the pads
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cpol", [0, 1])
@pytest.mark.parametrize("cpha", [0, 1])
def test_ENG04_modes_all_cpol_cpha_out(cpol, cpha):
    byte = 0xB4
    r = rig(f"LDI r0, {byte}\n XFER r0, 8, out\n" + HANG, eng_cfg(cpol, cpha))
    r.step(140)
    lead, trail = lead_trail(r)
    assert len(lead) == 8 and len(trail) == 8
    active, idle = 1 - cpol, cpol
    want = bits_of(byte)
    for i in range(8):
        lo, tr = r.at(lead[i]), r.at(trail[i])
        assert lo.pad_out[CLK] == active and r.at(lead[i] - 1).pad_out[CLK] == idle, (i, "lead")
        assert tr.pad_out[CLK] == idle and r.at(trail[i] - 1).pad_out[CLK] == active, (i, "trail")
        if cpha == 0:
            # data valid at the leading (sampling) edge, changes on trailing
            assert lo.pad_out[DOUT] == want[i], (i, "CPHA0 data at lead")
            if i < 7:
                assert tr.pad_out[DOUT] == want[i + 1], (i, "CPHA0 next bit on trail")
        else:
            # leading tick drives, trailing tick samples
            assert lo.pad_out[DOUT] == want[i], (i, "CPHA1 drive on lead")
            assert tr.pad_out[DOUT] == want[i], (i, "CPHA1 stable at trail")
    # no clock edges outside the job's 16 ticks
    clk = [rec.pad_out[CLK] for rec in r.recs]
    edges = sum(1 for x, y in zip(clk, clk[1:]) if x != y)
    assert edges == 16


@pytest.mark.parametrize("cpol", [0, 1])
@pytest.mark.parametrize("cpha", [0, 1])
def test_ENG04_modes_all_cpol_cpha_in(cpol, cpha):
    """CPHA 0 samples on the leading tick, CPHA 1 on the trailing tick (CON-05 path)."""
    byte = 0x6D
    src = "XFER 8, in\n" + HANG
    probe = rig(src, eng_cfg(cpol, cpha))
    probe.step(140)
    lead, trail = lead_trail(probe)
    samples = lead if cpha == 0 else trail
    want = bits_of(byte)
    # The bit for sample s must be the pad level 2 cycles before s; give each
    # bit the whole window between the previous sample's window and its own.
    edges = [s - 2 for s in samples]

    def ext(c):
        e = [1] * 8
        k = next((i for i, x in enumerate(edges) if c <= x), None)
        e[DIN] = want[k] if k is not None else 1
        return e

    r = rig(src, eng_cfg(cpol, cpha), ext=ext)
    r.step(140)
    assert r.ticks() == probe.ticks()
    assert r.recs[-1].result_valid[0]
    assert r.recs[-1].result[0] == byte


def test_ENG04_pin_source_never_drives_clk():
    t0 = eng_cfg(0, 0, tick_source=TickSource.PIN_EDGE,
                 pins=pins((DOUT, PP, 1), (DIN, IN, 1), (CLK, OD, 1), (3, PP, 0)))  # target SCL-like

    def ext(c):
        e = [1] * 8
        e[CLK] = 0 if c < 20 else ((c - 20) // 5) % 2 == 0
        return [int(x) for x in e]

    r = rig("LDI r0, 0xA5\n XFER r0, 8, out\n" + HANG, t0, ext=ext)
    r.step(150)
    assert len(r.ticks()) >= 16
    assert not any(rec.pad_oe[CLK] for rec in r.recs)
    assert [r.at(t).pad_out[DOUT] for t in r.ticks()[0:16:2]] == bits_of(0xA5)


def test_ENG05_first_bit_when_active_not_pending():
    """CPHA 0: the first bit is driven when the job becomes active, never at pending."""
    src = "LDI r0, 0x00\n LDI r1, 0xFF\n XFER r0, 2, out\n XFER r1, 2, out\n" + HANG
    r = rig(src, eng_cfg(0, 0))
    r.step(80)
    acc = r.timed_accepts()
    a1, a2 = acc[0], acc[1]
    # job 1 accepted into an empty queue: active at once, bit 0 (=0) driven in a1
    assert r.at(a1 - 1).pad_out[DOUT] == 1 and r.at(a1).pad_out[DOUT] == 0
    lead, trail = lead_trail(r, 4)
    done = trail[1]  # job 1 completes on its 2nd trailing tick
    assert a2 < done, "precondition: job 2 waits as pending"
    # while pending, DOUT keeps job 1's bits (all 0)
    assert all(r.at(c).pad_out[DOUT] == 0 for c in range(a1, done))
    # job 2 becomes active on the completing trailing tick: its first bit then
    assert r.at(done).pad_out[DOUT] == 1


# ---------------------------------------------------------------------------
# ENG-06: back-to-back jobs are contiguous
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lens", [(8, 8), (8, 1, 8)])
def test_ENG06_contiguous_back_to_back(lens):
    datas = [0xC3, 0x01, 0x5A][: len(lens)]
    src = "".join(f"LDI r{i}, {d}\n" for i, d in enumerate(datas))
    src += "".join(f"XFER r{i}, {n}, out\n" for i, n in enumerate(lens)) + HANG
    r = rig(src, eng_cfg(0, 0, per=4.0))
    r.step(200)
    total = sum(lens)
    ticks = r.ticks()
    assert len(ticks) >= 2 * total
    lead = ticks[0 : 2 * total : 2]
    got = [r.at(t).pad_out[DOUT] for t in lead]
    # an n-bit job sends the low n bits of rs, in the configured order
    want = sum((bits_of(d & ((1 << n) - 1), n) for d, n in zip(datas, lens)), [])
    assert got == want
    # tick spacing never stretched: every tick in the run belongs to a bit
    assert all(b - a == 4 for a, b in zip(ticks[: 2 * total], ticks[1 : 2 * total]))
    assert not any(r.at(c).miss[0] for c in range(ticks[0], ticks[2 * total - 1] + 1))


# ---------------------------------------------------------------------------
# ENG-01, ENG-03: widths and single-edge mode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("msb", [True, False])
def test_ENG01_in_16_bits_order(msb):
    """A 16-bit in job (single-edge) returns the word in the configured bit order."""
    word = 0xA35C
    src = "XFER 16, in\n" + HANG
    cfg = eng_cfg(clk_en=False, msb_first=msb, per=5.0)
    probe = rig(src, cfg)
    probe.step(120)
    samples = probe.ticks()[:16]
    order = [int(b) for b in f"{word:016b}"]
    if not msb:
        order = order[::-1]
    edges = [s - 2 for s in samples]

    def ext(c):
        e = [1] * 8
        k = next((i for i, x in enumerate(edges) if c <= x), None)
        e[DIN] = order[k] if k is not None else 1
        return e

    r = rig(src, cfg, ext=ext)
    r.step(120)
    assert r.recs[-1].result[0] == word


def test_ENG03_single_edge_one_tick_per_bit():
    r = rig("LDI r0, 0x96\n XFER r0, 8, out\n" + HANG, eng_cfg(clk_en=False, per=5.0))
    r.step(100)
    ticks = r.ticks()
    assert [r.at(t).pad_out[DOUT] for t in ticks[:8]] == bits_of(0x96)
    assert all(r.at(t - 1).pad_out[DOUT] != r.at(t).pad_out[DOUT]
               for t, a, b in zip(ticks[1:8], bits_of(0x96), bits_of(0x96)[1:]) if a != b)
    assert not any(rec.pad_oe[CLK] and rec.pad_out[CLK] != 0 for rec in r.recs), "clock driven"


# ---------------------------------------------------------------------------
# ENG-07, ENG-08, ENG-09
# ---------------------------------------------------------------------------


def test_ENG07_out_result_is_data_and_overrun():
    src = "LDI r0, 0x3C\n XFER r0, 8, out\n LDI r1, 0x11\n XFER r1, 4, out\n" + HANG
    r = rig(src, eng_cfg(0, 0, per=3.0))
    r.step(140)
    first_done = next(rec.cycle for rec in r.recs if rec.result_valid[0])
    assert r.at(first_done).result[0] == 0x3C
    assert not r.at(first_done).overrun[0]
    assert r.recs[-1].overrun[0], "second result while the first was not taken"
    assert r.recs[-1].result[0] == 0x11


def _arb_cfg(**kw):
    # DOUT and DIN are distinct logical pins on the same open-drain wire (I2C SDA).
    return eng_cfg(0, 0, per=6.0,
                   pins=pins((DOUT, OD, 1), (DOUT, IN, 1), (CLK, PP, 0), (3, PP, 0)), **kw)


def test_ENG08_arb_flag():
    src = "LDI r0, 0xF0\n XFER r0, 8, both\n" + HANG
    probe = rig(src, _arb_cfg())
    probe.step(140)
    assert not probe.recs[-1].arb[0], "no ARB without a competing driver"
    lead = probe.ticks()[0::2]
    # Another driver holds SDA low around the 2nd bit (a driven 1).
    lo, hi = lead[1] - 4, lead[1] + 1

    def ext(c):
        e = [1] * 8
        e[DOUT] = 0 if lo <= c <= hi else 1
        return e

    r = rig(src, _arb_cfg(), ext=ext)
    r.step(140)
    arb_at = next(rec.cycle for rec in r.recs if rec.arb[0])
    assert arb_at == lead[1], "ARB must set on the sample of the lost bit"


def test_ENG08_no_arb_when_driving_zero():
    src = "LDI r0, 0x00\n XFER r0, 8, both\n" + HANG
    r = rig(src, _arb_cfg(), ext=lambda c: [0] + [1] * 7)
    r.step(140)
    assert not r.recs[-1].arb[0]


@pytest.mark.parametrize("clash", [(0, 0, 2), (0, 1, 1), (2, 1, 2)])
def test_ENG09_reject_shared_pins(clash):
    dout, din, clk = clash
    r = rig("start: SET lp3=1\n JMP AL, start\n",
            eng_cfg(0, 0, dout_lp=dout, din_lp=din, clk_lp=clk))
    r.step(20)
    assert r.recs[-1].cfg_err[0], "ERR.CFG not set"
    assert not r.recs[-1].enable_r[0], "thread enabled despite the bad configuration"
    assert not any(rec.slot == 0 for rec in r.recs), "rejected thread executed"
    assert not any(rec.pad_oe[3] for rec in r.recs)


def test_ENG09_shared_pins_fine_without_engine_clock():
    r = rig("SET lp3=1\n" + HANG, eng_cfg(clk_en=False, dout_lp=0, din_lp=0, clk_lp=0))
    r.step(20)
    assert not r.recs[-1].cfg_err[0]
    assert r.recs[-1].pad_out[3] == 1 and r.recs[-1].pad_oe[3]


def test_ENG02_no_indexed_select():
    """The engine is a shift register: no shift by a variable, no bit indexing."""
    from tick import lane2

    src = inspect.getsource(lane2.Engine) + inspect.getsource(lane2.Job)
    bad = re.findall(r"(?:<<|>>)\s*(?![0-9])[\w(]", src)
    bad += re.findall(r"\bbin\(|\[\s*\w+\s*\]\s*for|\bdata\s*>>", src)
    assert not bad, bad


# --- added after the G0-4 mutation re-run --------------------------------------


def test_ENG05_cpha0_no_drive_after_last_bit():
    """CPHA = 0: the trailing tick of the last bit drives nothing; DOUT keeps
    the last bit (no extra bit is shifted out)."""
    r = rig("LDI r0, 0x01\n XFER r0, 8, out\n" + HANG, eng_cfg(0, 0))
    r.step(140)
    lead, trail = lead_trail(r)
    assert r.at(trail[7] - 1).pad_out[DOUT] == 1
    assert all(r.at(c).pad_out[DOUT] == 1 for c in range(trail[7], trail[7] + 20))


def test_ENG08_single_edge_compares_with_bit_before_tick():
    """Single-edge: on the tick that drives a 1 after a 0, the sample still sees
    the 0 that was on the wire; compared with the earlier bit (0) that is no ARB."""
    cfg = _arb_cfg(clk_en=False)
    r = rig("LDI r0, 0x0F\n XFER r0, 8, both\n" + HANG, cfg)
    r.step(140)
    assert len(r.ticks()) >= 8
    assert not any(rec.arb[0] for rec in r.recs)
