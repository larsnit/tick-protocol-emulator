"""Assembler accept/reject checks."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

import pytest

from tick import assemble
from tick.isa import *
from tick.isa import WaitTc, encode_wait


ROOT = Path(__file__).resolve().parents[2]


def test_assemble_uart_tx():
    """Assembler accepts uart_tx.asm without error."""
    words = assemble((ROOT / "sw" / "programs" / "uart_tx.asm").read_text())
    assert len(words) == 10
    assert decode(words[0])["op"] == Op.WAIT
    assert decode(words[2])["op"] == Op.SET
    assert decode(words[2])["timed"] is True


def test_assemble_all_programs():
    """All sw/programs assemble without error."""
    for name in (
        "uart_tx.asm",
        "uart_rx.asm",
        "spi_target.asm",
        "spi_controller.asm",
        "i2c_controller.asm",
        "i2c_target.asm",
        "ws2812.asm",
    ):
        words = assemble((ROOT / "sw" / "programs" / name).read_text())
        assert 1 <= len(words) <= 64, name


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


ROOT = Path(__file__).resolve().parents[2]


def test_assembler_rejects_tick_wait_with_rearm_or_idle():
    """Assembler rejects WAIT tick combined with rearm or idle."""
    with pytest.raises(ValueError, match="[Tt]ick"):
        assemble("WAIT tick, rearm\nhang: JMP AL, hang\n")
    with pytest.raises(ValueError, match="[Tt]ick"):
        assemble("WAIT tick, idle\nhang: JMP AL, hang\n")
