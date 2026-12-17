"""G0-4c: in-job release (P5, ENG-13) and ARB release + ARB trap (P6, ENG-14),
requirements 0.2.5. Conventions as in test_lane_timer_queue.py (ISS-07): pads
read after step(c) are the pads during c+1, so a drive with action cycle a is
seen after step(a); a level given to step(M) is visible from M+2.
"""

from __future__ import annotations

import pytest

from tick.assembler import link_threads

from lanerig import HANG, IN, OD, PP, lane0, pins, rig

SDA, CLK = 0, 2  # DOUT (lp0) and DIN (lp1) share physical pin 0 where noted


def _cfg(cpha=0, dout_mode=OD, shared=True, **kw):
    din_phys = SDA if shared else 1
    d = lane0(per=6.0, phase=2, clk_en=True, cpol=False, cpha=bool(cpha),
              dout_lp=0, din_lp=1, clk_lp=2, msb_first=True,
              pins=pins((SDA, dout_mode, 1), (din_phys, IN, 1), (CLK, PP, 0), (3, PP, 0)))
    d.update(kw)
    return d


def _pulls(rec, p=SDA):
    return bool(rec.pad_oe[p] and rec.pad_out[p] == 0)


def _result(r):
    return next(rec.result[0] for rec in reversed(r.recs) if rec.result_valid[0])


# ---------------------------------------------------------------------------
# ENG-13 (P5)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cpha", [0, 1])
def test_ENG13_in_job_releases_open_drain_after_ack(cpha):
    """Target side of I2C: drive ACK (0) for one bit, then read a byte. The
    in-job releases SDA on its first drive point: activation with CPHA = 0,
    the leading tick with CPHA = 1. Nobody else drives, so it reads 0xFF."""
    src = "LDI r0, 0\n XFER r0, 1, out\n XFER 8, in\n" + HANG
    r = rig(src, _cfg(cpha))
    r.step(200)
    t = r.ticks()
    ack = [c for c in range(t[0] - 2, t[1] + 1) if _pulls(r.at(c))]
    assert ack, "precondition: the ACK bit pulls SDA"
    release = t[1] if cpha == 0 else t[2]
    assert _pulls(r.at(release - 1)), "SDA released early"
    assert not _pulls(r.at(release)), (cpha, "SDA not released at the in-job's drive point")
    assert not any(_pulls(rec) for rec in r.recs if rec.cycle >= release)
    assert _result(r) == 0xFF


@pytest.mark.parametrize("cpha", [0, 1])
def test_ENG13_controller_sees_nack_on_empty_bus(cpha):
    """Controller side: address byte ending in a 0 bit, then a 1-bit in-job for
    the ACK. With no target the line must read 1 (NACK), not the stale 0."""
    src = "LDI r0, 0xA4\n XFER r0, 8, out\n XFER 1, in\n" + HANG
    r = rig(src, _cfg(cpha))
    r.step(200)
    assert _result(r) & 1 == 1


def test_ENG13_push_pull_drives_high_oe_unchanged_on():
    src = "LDI r0, 0\n XFER r0, 1, out\n XFER 4, in\n" + HANG
    r = rig(src, _cfg(0, dout_mode=PP, shared=False))
    r.step(150)
    t = r.ticks()
    assert r.at(t[1] - 1).pad_out[SDA] == 0
    for c in range(t[1], t[9] + 1):
        assert r.at(c).pad_oe[SDA] and r.at(c).pad_out[SDA] == 1, c


def test_ENG13_push_pull_oe_unchanged_off():
    """OE switched off by SET.E stays off: an in-job never turns DOUT on."""
    src = "SET.E lp0=0\n XFER 8, in\n" + HANG
    r = rig(src, _cfg(0, dout_mode=PP, shared=False))
    r.step(150)
    t = r.ticks()
    assert len(t) >= 16
    assert not any(rec.pad_oe[SDA] for rec in r.recs if rec.cycle >= 5)


# ---------------------------------------------------------------------------
# ENG-14 (P6)
# ---------------------------------------------------------------------------

# 0x8F: bit 1 (a driven 0) never loses; bit 0 (a 1) is where the competitor wins.
# After the loss, bits 1..3 (0s) would pull SDA; ENG-14 releases them.
ARB_WORD = 0x8F


def _arb_ext(r_probe):
    lead = r_probe.ticks()[0::2]
    lo, hi = lead[0] - 4, lead[0] + 1

    def ext(c):
        e = [1] * 8
        e[SDA] = 0 if lo <= c <= hi else 1
        return e

    return ext, lead


def _arb_src(word=ARB_WORD):
    return (f"start: LDI r0, {word}\n XFER r0, 8, both\n loop: LDI r3, 0\n JMP AL, loop\n"
            "h1: LDI r2, 1\n hang: JMP AL, hang\n")


def test_ENG14_arb_releases_rest_of_job():
    src = _arb_src()
    probe = rig(src, _cfg(0))
    probe.step(150)
    plead = probe.ticks()[0::2]
    assert any(_pulls(rec) for rec in probe.recs if plead[1] <= rec.cycle <= plead[3]), \
        "precondition: without a competitor the 0 bits pull SDA"
    ext, lead = _arb_ext(probe)
    r = rig(src, _cfg(0), ext=ext)
    r.step(150)
    arb_at = next(rec.cycle for rec in r.recs if rec.arb[0])
    assert arb_at == lead[0]
    assert not any(_pulls(rec) for rec in r.recs if rec.cycle >= arb_at), \
        "DOUT must stay released for the rest of the job"
    # the job still completes and the received word is what was on the wire
    assert _result(r) == 0x7F


def test_ENG14_next_job_drives_again():
    """The release lasts only for the rest of the job that lost."""
    src = (f"LDI r0, {ARB_WORD}\n XFER r0, 8, both\n LDI r1, 0\n XFER r1, 8, out\n" + HANG)
    probe = rig(src, _cfg(0))
    probe.step(250)
    ext, lead = _arb_ext(probe)
    r = rig(src, _cfg(0), ext=ext)
    r.step(250)
    t = r.ticks()
    assert any(_pulls(rec) for rec in r.recs if rec.cycle >= t[16])


def test_ENG14_arb_trap_vector():
    src = _arb_src()
    img = link_threads([src, HANG])
    h1 = img.symbols["t0.h1"]
    probe = rig(src, _cfg(0))
    probe.step(150)
    ext, lead = _arb_ext(probe)

    off = rig(src, _cfg(0), ext=ext)
    off.step(150)
    assert off.chip.core.threads[0].regs[2] == 0, "no trap without ARB_TRAP enable"

    r = rig(src, _cfg(0, arb_trap=True, arb_vector=h1), ext=ext)
    r.step(150)
    v = next(rec.cycle for rec in r.recs if rec.arb[0])
    assert r.chip.core.threads[0].regs[2] == 1, "ARB trap did not redirect to its vector"
    hx = next(c for c in range(v + 1, v + 8)
              if r.at(c).slot == 0 and r.at(c - 1).pc[0] == h1)
    assert hx <= v + 4, "CON-09 bound"
    # the trap cancels the job (Q-10): it never completes
    assert not any(rec.result_valid[0] for rec in r.recs)


def test_ENG14_no_trap_without_loss():
    src = _arb_src()
    img = link_threads([src, HANG])
    r = rig(src, _cfg(0, arb_trap=True, arb_vector=img.symbols["t0.h1"]))
    r.step(150)
    assert r.chip.core.threads[0].regs[2] == 0
    assert _result(r) == ARB_WORD
