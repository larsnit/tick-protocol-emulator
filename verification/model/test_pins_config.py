"""Pin modes, PINIDLE, ERR.MAP/CFG, and enable settle without false edges."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, PinMode, TickSource, assemble
from tick.isa import *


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


def test_jmp_err_on_map():
    """JMP ERR must take when ERR.MAP is set (dual logical→physical map)."""
    m = Machine()
    m.load(
        assemble(
            """
            LDI r0, 0
            LDI r0, 0
            JMP ERR, got
            bad: SET lp2=1
            hang: JMP AL, hang
            got: SET lp0=0
            hang2: JMP AL, hang2
            """
        ),
        [
            {
                "per": 8.0,
                "pins": [
                    {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1},
                    {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
                    {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
                ],
            }
        ],
    )
    for _ in range(10):
        m.step()
    assert m.ctx[0].map_err
    assert m.phys_oe[0] and m.phys_drive[0] == 0
    assert not (m.phys_oe[2] and m.phys_drive[2] == 1)


def test_jmp_err_on_cfg():
    """JMP ERR must take when ERR.CFG is set (config write while enabled)."""
    m = Machine()
    m.load(
        assemble(
            """
            JMP ERR, got
            bad: SET lp0=1
            hang: JMP AL, hang
            got: SET lp0=0
            hang2: JMP AL, hang2
            """
        ),
        [{"per": 8.0, "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}]}],
    )
    # Write PINMODE while enabled → sticky CFG.
    m.cfg_write(0x12, 0x00)
    assert m.ctx[0].cfg_err
    for _ in range(8):
        m.step()
    assert m.phys_oe[0] and m.phys_drive[0] == 0


def test_configure_applies_pinidle_to_drive():
    """PINIDLE must update push-pull drive (PINMODE often lands first with idle default 1)."""
    m = Machine()
    m.load(
        assemble("hang: JMP AL, hang\n"),
        [
            {
                "pins": [
                    {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
                    {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
                ],
            }
        ],
    )
    c = m.ctx[0]
    assert (c.drive_val & 0b101) == 0
    m.step()
    assert m.phys_oe[0] and m.phys_drive[0] == 0
    assert m.phys_oe[2] and m.phys_drive[2] == 0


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


def test_enable_does_not_trap_on_idle_settle_edge():
    """PP idle=0 must not produce a latched/trap EDGE_FALL just after enable."""
    cfg = {
        "per": 8.0,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0, "glitch_filter": True},
        ],
        "events": [
            {
                "kind": EventKind.EDGE_FALL,
                "pin": 0,
                "latched": True,
                "trap": True,
                "vector": 2,
            },
        ],
    }
    img = assemble(
        "start: JMP AL, start\nnop1: JMP AL, nop1\nhandler: JMP AL, handler\n"
    )
    m = Machine()
    m.load(img, [cfg])
    # Hold external high; own idle drive is 0 — the dangerous settle path.
    m.phys_ext = [1] * 8
    for _ in range(16):
        m.step()
        assert m.ctx[0].pc == 0, (
            f"phantom trap to pc={m.ctx[0].pc} pending={m.ctx[0].ev_pending:#x} "
            f"evf={m.ctx[0].evf:#x}"
        )
        assert m.ctx[0].ev_pending == 0
        assert m.ctx[0].evf == 0
