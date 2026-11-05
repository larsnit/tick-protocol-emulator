"""Event pending/EVCLR, trap priority, WAIT completion, trap cancels engine."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, PinMode, TickSource, assemble
from tick.isa import *


ROOT = Path(__file__).resolve().parents[2]


def test_event_trap_clears_only_winning_pending():
    """Event trap clears only that event's latched pending; others stay."""
    m = Machine()
    m.load(
        assemble("hang: JMP AL, hang\n"),
        [
            {
                "per": 8.0,
                "pins": [
                    {"physical": 0, "mode": PinMode.INPUT, "idle": 1},
                    {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
                ],
                "events": [
                    {
                        "kind": EventKind.EDGE_FALL,
                        "pin": 0,
                        "latched": True,
                        "trap": True,
                        "vector": 0,
                    },
                    {
                        "kind": EventKind.EDGE_FALL,
                        "pin": 1,
                        "latched": True,
                        "trap": False,
                        "vector": 0,
                    },
                ],
            }
        ],
    )
    # Settle sync high, then fall both pins → both pending; EV0 traps.
    m.phys_ext = [1, 1, 1, 1, 1, 1, 1, 1]
    for _ in range(4):
        m.step()
    m.phys_ext = [0, 0, 1, 1, 1, 1, 1, 1]
    for _ in range(4):
        m.step()
        if m.ctx[0].evf & 1:
            break
    assert m.ctx[0].evf & 0x01
    # EV0 pending cleared by its trap; EV1 pending must remain.
    assert (m.ctx[0].ev_pending & 0x1) == 0
    assert (m.ctx[0].ev_pending & 0x2) != 0


def test_same_cycle_event_traps_lower_index_wins():
    """Two live trap edges same cycle: lower event index wins; EVF = that bit."""
    m = Machine()
    m.load(
        assemble("hang: JMP AL, hang\nv1: JMP AL, v1\nv2: JMP AL, v2\n"),
        [
            {
                "per": 8.0,
                "pins": [
                    {"physical": 0, "mode": PinMode.INPUT, "idle": 1},
                    {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
                ],
                "events": [
                    {
                        "kind": EventKind.EDGE_FALL,
                        "pin": 0,
                        "trap": True,
                        "vector": 1,
                    },
                    {
                        "kind": EventKind.EDGE_FALL,
                        "pin": 1,
                        "trap": True,
                        "vector": 2,
                    },
                ],
            }
        ],
    )
    m.phys_ext = [1, 1, 1, 1, 1, 1, 1, 1]
    for _ in range(4):
        m.step()
    m.phys_ext = [0, 0, 1, 1, 1, 1, 1, 1]
    for _ in range(4):
        m.step()
        if m.ctx[0].pc == 1:
            break
    assert m.ctx[0].pc == 1
    assert m.ctx[0].evf == 0x01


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


def test_trap_cancels_engine():
    """A trap cancels in-flight engine/queue work and idles pins."""
    words = assemble(
        """
        idle: WAIT ev1
              SET.E miso=on
        hang: JMP AL, hang
        desel: SET.E miso=off
               JMP AL, idle
        """
    )
    m = Machine()
    m.load(
        words,
        [
            {
                "pins": [
                    {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
                    {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
                ],
                "events": [
                    {"kind": EventKind.LEVEL_LOW, "pin": 1},
                    {"kind": EventKind.EDGE_RISE, "pin": 1, "trap": True, "vector": 3},
                ],
            }
        ],
    )
    from tick.iss import Job, TimedOp
    from tick.isa import XferMode

    c = m.ctx[0]
    c.timed_active = TimedOp("xfer", job=Job(XferMode.OUT, 8, 0xAA))
    m.phys_ext[1] = 0
    for _ in range(6):
        m.step()
    m.phys_ext[1] = 1
    for _ in range(6):
        m.step()
    assert c.timed_active is None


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


def test_latched_edge_before_wait_is_caught():
    """A latched edge before WAIT remains visible."""
    m = _run_edge_before_wait(latched=True)
    w = m.host_pop()
    assert w is not None and w.data == 0xA5
    assert m.ctx[0].ev_pending == 0


def test_pulse_edge_before_wait_is_lost():
    """A pulse edge before WAIT is lost."""
    m = _run_edge_before_wait(latched=False)
    assert m.host_pop() is None
    assert m.ctx[0].waiting
    assert m.ctx[0].ev_pending == 0


def test_evclr_drops_stale_latched_edge():
    """EVCLR clears a stale latched edge before WAIT."""
    from tick.isa import Spr

    nops = "\n".join(["ALU MOV r0, r0"] * 12)
    src = f"""
        {nops}
        LDI  r1, 0x01
        MTS  EVCLR, r1
    wait: WAIT ev0
          LDI  r0, 0x5A
          PUSH r0, DATA
    hang: JMP  AL, hang
    """
    m = Machine()
    m.load(assemble(src), [_edge_before_wait_cfg(latched=True)])
    m.phys_ext[0] = 1
    for _ in range(4):
        m.step()
    m.phys_ext[0] = 0
    # Let the edge latch, then run through EVCLR and into WAIT.
    for _ in range(40):
        m.step()
        if m.ctx[0].waiting:
            break
    assert m.ctx[0].waiting
    assert m.ctx[0].ev_pending == 0
    assert m._read_spr(m.ctx[0], Spr.EVCLR) == 0
    # Stay in WAIT: stale edge must not fire.
    for _ in range(20):
        m.step()
    assert m.host_pop() is None
    assert m.ctx[0].waiting


def test_soft_wait_ev0_ignores_host_unless_host_data_kind():
    """WAIT ev0 with LEVEL_HIGH must not complete merely because the host FIFO has data."""
    cfg = {
        "per": 4.0,
        "pins": [
            {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 0},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 1},
            {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 0},
        ],
        "events": [{"kind": EventKind.LEVEL_HIGH}],
    }
    src = """
    LDI r1, 12
    settle: JMP r1--, settle
    WAIT ev0
    SET.E lp2=0
    hang: JMP AL, hang
    """
    m = Machine()
    m.load(assemble(src), [cfg])
    m.host_push(0x11)
    for _ in range(40):
        m.step()
    assert m.ctx[0].waiting
    assert (m.ctx[0].drive_oe >> 2) & 1  # SET.E not reached

    cfg2 = dict(cfg)
    cfg2["events"] = [{"kind": EventKind.HOST_DATA}]
    m2 = Machine()
    m2.load(assemble(src), [cfg2])
    m2.host_push(0x22)
    for _ in range(40):
        m2.step()
    assert not m2.ctx[0].waiting
    assert not ((m2.ctx[0].drive_oe >> 2) & 1)


ROOT = Path(__file__).resolve().parents[2]


def test_wait_event_and_tick_same_cycle_both_evf_no_miss():
    """Event and tick same cycle: EVF has both bits, tick consumed, no MISS."""
    # EDGE_FALL delayed through the 2-flop sync so the live edge lands on the
    # first timer tick after WAIT posts (PER=4; drop phys at cycle 2).
    m = Machine()
    m.load(
        assemble(
            """
            WAIT  ev0|tick, stop
            LDI   r0, 0x5A
            PUSH  r0, DATA
            hang: JMP AL, hang
            """
        ),
        [
            {
                "per": 4.0,
                "pins": [{"physical": 0, "mode": PinMode.INPUT, "idle": 1}],
                "events": [{"kind": EventKind.EDGE_FALL, "pin": 0}],
            }
        ],
    )
    m.phys_ext = [1] * 8
    for cy in range(20):
        if cy == 2:
            m.phys_ext[0] = 0
        m.step()
        if m.core_to_host:
            break
    assert m.ctx[0].evf & 0x01, f"EVF missing EV0: {m.ctx[0].evf:#x}"
    assert m.ctx[0].evf & 0x10, f"EVF missing TICK: {m.ctx[0].evf:#x}"
    assert not m.ctx[0].miss
    w = m.host_pop()
    assert w is not None and w.data == 0x5A
