"""Engine clock (CLK_EN) and effective tick-pin selection."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, PinMode, TickSource, assemble
from tick.isa import *


ROOT = Path(__file__).resolve().parents[2]


def _cfg(*, tick_pin: int, clk_lp: int, clk_en: bool = False):
    return {
        "per": 8.0,
        "tick_source": TickSource.PIN_EDGE,
        "tick_pin": tick_pin,
        "tick_on_rise": True,
        "clk_en": clk_en,
        "cpol": False,
        "cpha": False,
        "dout_lp": 0,
        "din_lp": 0,
        "clk_lp": clk_lp,
        "msb_first": True,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ],
        "events": [{"kind": EventKind.LEVEL_HIGH, "pin": 0}],
    }


def test_mts_ecfg_clk_en_uses_clk_lp_not_tick_pin():
    """MTS ECFG sets CLK_EN while TICK.pin ≠ CLK_LP → ticks from CLK_LP.

    Clearing CLK_EN → ticks from TICK.pin again. No ERR.CFG for the mismatch.
    """
    # WAIT tick, stop — each pin tick completes one wait then we re-post.
    img = assemble(
        """
        wait: WAIT tick, stop
              LDI  r0, 0x01
              ALU  ADD r1, r0
              JMP  AL, wait
        """
    )
    # tick_pin=LP1 (phys1), clk_lp=LP2 (phys2) — deliberately different.
    m = Machine()
    m.load(img, [_cfg(tick_pin=1, clk_lp=2, clk_en=False)])
    assert m.ctx[0].tick_pin == 1
    assert m.ctx[0].clk_lp == 2
    assert not m.ctx[0].cfg_err

    # Settle sync; then toggle only TICK.pin (phys1) — should tick.
    m.phys_ext = [0, 0, 0, 1, 1, 1, 1, 1]
    for _ in range(8):
        m.step()
    before = m.ctx[0].regs[1]
    m.phys_ext[1] = 1  # rise on tick_pin
    # Sync settles; tick completes; next insn same cycle (B).
    for _ in range(4):
        m.step()
    assert m.ctx[0].regs[1] == (before + 1) & 0xFF

    # Enable CLK_EN via MTS ECFG (MSB=1 so nibble=0b0011 → bits CLK_EN|MSB).
    # ECFG: bit0 MSB, bit1 CLK_EN, bit2 CPHA, bit3 CPOL.
    img2 = assemble(
        """
              LDI  r2, 0x03
              MTS  ECFG, r2
        wait: WAIT tick, stop
              LDI  r0, 0x01
              ALU  ADD r1, r0
              JMP  AL, wait
        """
    )
    m2 = Machine()
    m2.load(img2, [_cfg(tick_pin=1, clk_lp=2, clk_en=False)])
    m2.phys_ext = [0, 0, 0, 1, 1, 1, 1, 1]
    for _ in range(8):
        m2.step()  # LDI + MTS
    assert m2.ctx[0].ecfg_clk_en
    assert m2.ctx[0].tick_pin == 1  # field not rewritten
    assert not m2.ctx[0].cfg_err

    before = m2.ctx[0].regs[1]
    # Rise on TICK.pin only — must NOT tick (CLK_EN uses CLK_LP).
    m2.phys_ext[1] = 1
    for _ in range(4):
        m2.step()
    assert m2.ctx[0].regs[1] == before

    # Both-edge tick on CLK_LP (phys2).
    m2.phys_ext[2] = 1
    for _ in range(4):
        m2.step()
    assert m2.ctx[0].regs[1] == (before + 1) & 0xFF

    # Clear CLK_EN → TICK.pin wins again.
    img3 = assemble(
        """
              LDI  r2, 0x01
              MTS  ECFG, r2
        wait: WAIT tick, stop
              LDI  r0, 0x01
              ALU  ADD r1, r0
              JMP  AL, wait
        """
    )
    m3 = Machine()
    m3.load(img3, [_cfg(tick_pin=1, clk_lp=2, clk_en=True)])
    m3.phys_ext = [0, 1, 0, 1, 1, 1, 1, 1]
    for _ in range(8):
        m3.step()
    assert not m3.ctx[0].ecfg_clk_en
    before = m3.ctx[0].regs[1]
    m3.phys_ext[2] = 1  # CLK_LP edge — ignored when CLK_EN off (rise-only on pin1)
    for _ in range(4):
        m3.step()
    assert m3.ctx[0].regs[1] == before
    m3.phys_ext[1] = 0
    for _ in range(4):
        m3.step()
    m3.phys_ext[1] = 1  # rise on TICK.pin
    for _ in range(4):
        m3.step()
    assert m3.ctx[0].regs[1] == (before + 1) & 0xFF


ROOT = Path(__file__).resolve().parents[2]


def _cfg_pushpull(per: float = 8.0):
    return {
        "per": per,
        "phase": 0,
        "tick_source": TickSource.TIMER,
        "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}],
    }


def _run_edges(src: str, per: float = 8.0, cycles: int = 200):
    m = Machine()
    m.load(assemble(src), [_cfg_pushpull(float(per))])
    edges = []
    prev = 1
    for _ in range(cycles):
        m.step()
        cur = m.phys_drive[0] if m.phys_oe[0] else 1
        if cur != prev:
            edges.append((m.cycle, cur))
            prev = cur
    return edges, m


def _run_edge_sweep(src: str, per: float = 8.0, cycles: int = 120):
    """RTL-aligned: edge cycle = step index; return (edges, first_miss_cycle)."""
    m = Machine()
    m.load(assemble(src), [_cfg_pushpull(float(per))])
    assert m.ctx[0].enabled and not m.ctx[1].enabled
    edges, prev, miss = [], None, None
    for cy in range(cycles):
        m.step()
        cur = m.phys_drive[0] if m.phys_oe[0] else 1
        if prev is not None and cur != prev:
            edges.append((cy, cur))
        prev = cur
        if miss is None and m.ctx[0].miss:
            miss = cy
    return edges, miss


def test_engine_clk_two_ticks_per_bit_cpha1():
    """Engine clock: with clk_en, each bit takes 2 ticks; CPHA=1 changes data on leading."""
    src = """
        LDI r0, 0x80
        XFER r0, 2, out
        hang: JMP AL, hang
    """
    m = Machine()
    m.load(
        assemble(src),
        [
            {
                "per": 4.0,
                "msb_first": True,
                "clk_en": True,
                "cpha": True,
                "cpol": False,
                "dout_lp": 0,
                "clk_lp": 2,
                "pins": [
                    {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
                    {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
                    {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
                ],
            }
        ],
    )
    # CLK must start at CPOL idle (0) so the first leading edge is a rise.
    m.step()
    assert (m.phys_drive[2] if m.phys_oe[2] else 0) == 0
    trace_d, trace_c = [], []
    for _ in range(40):
        m.step()
        trace_d.append(m.phys_drive[0] if m.phys_oe[0] else 0)
        trace_c.append(m.phys_drive[2] if m.phys_oe[2] else 0)
    # Clock should rise twice (2 bits × leading edges)
    rises = [i for i in range(1, len(trace_c)) if trace_c[i - 1] == 0 and trace_c[i] == 1]
    assert len(rises) >= 2, (rises, trace_c[:30])
    # Spacing between leading edges ≈ 2*PER
    assert rises[1] - rises[0] == 8, rises


def _edge_before_wait_cfg(*, latched: bool):
    return {
        "per": 8.0,
        "phase": 0,
        "tick_source": TickSource.TIMER,
        "pins": [{"physical": 0, "mode": PinMode.INPUT, "idle": 1}],
        "events": [{"kind": EventKind.EDGE_FALL, "pin": 0, "latched": latched}],
    }


def _run_edge_before_wait(*, latched: bool) -> Machine:
    """Falling edge while still in pad NOPs; WAIT runs after the pulse is gone."""
    # 16 NOPs ≫ sync delay so the pulse cycle cannot overlap WAIT.
    nops = "\n".join(["ALU MOV r0, r0"] * 16)
    src = f"""
        {nops}
    wait: WAIT ev0
          LDI  r0, 0xA5
          PUSH r0, DATA
    hang: JMP  AL, hang
    """
    m = Machine()
    m.load(assemble(src), [_edge_before_wait_cfg(latched=latched)])
    m.phys_ext[0] = 1
    for _ in range(4):
        m.step()
    # Edge while PC is still in the pad region.
    m.phys_ext[0] = 0
    for _ in range(40):
        m.step()
        if m.core_to_host:
            break
    return m
