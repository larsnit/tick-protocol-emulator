"""MISS detection, policies, stretch, and MFS PC on MISS trap."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, MissPolicy, PinMode, TickSource, assemble
from tick.isa import *


ROOT = Path(__file__).resolve().parents[2]


def test_miss_stretch_holds_only_clock_pin_low():
    """Stretch must OD-drive only CLK_LP low; other OD pins stay released."""
    m = Machine()
    m.load(
        assemble(
            """
            SET.T lp0=1
            hang: JMP AL, hang
            """
        ),
        [
            {
                "per": 4.0,
                "clk_lp": 2,
                "dout_lp": 0,
                "miss_policy": MissPolicy.STRETCH,
                "pins": [
                    {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1},
                    {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
                    {"physical": 2, "mode": PinMode.OPENDRAIN, "idle": 1},
                    {"physical": 3, "mode": PinMode.OPENDRAIN, "idle": 1},
                ],
            }
        ],
    )
    # Run until first MISS (tick with empty queue after SET.T completes).
    for _ in range(20):
        m.step()
        if m.ctx[0].stretching:
            break
    assert m.ctx[0].stretching
    c = m.ctx[0]
    # CLK_LP=2 held low by stretch; LP3 (OD, never written) must remain released.
    assert (c.drive_oe & (1 << 2)) and ((c.drive_val >> 2) & 1) == 0
    assert (c.drive_oe & (1 << 3)) == 0
    # LP0 may still be driven by SET.T=1 (released OD); stretch must not force it low.
    assert not ((c.drive_oe & (1 << 0)) and ((c.drive_val >> 0) & 1) == 0)


def test_miss_stretch_ends_when_timed_job_consumed():
    """Stretch must clear (and release CLK_LP) when IN.T is ticked after a MISS stretch."""
    m = Machine()
    # SET.T then a long r1-- drain so the queue stays empty (MISS stretch) before IN.T.
    m.load(
        assemble(
            """
            SET.T lp0=1
            LDI   r1, 30
            drain: JMP r1--, drain
            IN.T  lp1
            hang: JMP AL, hang
            """
        ),
        [
            {
                "per": 4.0,
                "clk_lp": 2,
                "dout_lp": 0,
                "miss_policy": MissPolicy.STRETCH,
                "pins": [
                    {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1},
                    {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
                    {"physical": 2, "mode": PinMode.OPENDRAIN, "idle": 1},
                    {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
                ],
            }
        ],
    )
    saw_stretch = False
    saw_in_posted = False
    for _ in range(200):
        m.step()
        c = m.ctx[0]
        if c.stretching:
            saw_stretch = True
        act = c.timed_active
        if act is not None and act.kind == "in":
            saw_in_posted = True
            # After the tick that consumes IN.T, stretch must already be clear.
            # (Same-cycle observe: waiting cleared, IN.T promoted away.)
        if saw_stretch and saw_in_posted and act is None and not c.waiting:
            assert not c.stretching, "IN.T consume must end stretch before next miss"
            assert (c.drive_oe & (1 << 2)) == 0
            break
    else:
        pytest.fail("never saw stretch then IN.T completion")
    assert saw_stretch and saw_in_posted


def test_miss_trap_clears_no_pending():
    """MISS trap must not clear latched pending flags."""
    m = Machine()
    m.load(
        assemble(
            """
            SET.T lp0=1
            hang: JMP AL, hang
            trapv: JMP AL, trapv
            """
        ),
        [
            {
                "per": 4.0,
                "miss_policy": MissPolicy.TRAP,
                "miss_vector": 2,
                "pins": [
                    {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1},
                    {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
                ],
                "events": [
                    {
                        "kind": EventKind.EDGE_FALL,
                        "pin": 1,
                        "latched": True,
                        "trap": False,
                    }
                ],
            }
        ],
    )
    m.phys_ext = [1] * 8
    for _ in range(4):
        m.step()
    m.phys_ext = [1, 0] + [1] * 6
    for _ in range(4):
        m.step()
    assert m.ctx[0].ev_pending & 1
    # Drain SET.T then hit empty-queue MISS → trap to vector 2.
    for _ in range(40):
        m.step()
        if m.ctx[0].pc == 2:
            break
    assert m.ctx[0].pc == 2
    assert m.ctx[0].ev_pending & 1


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


def test_miss_iff_empty_queue_while_running():
    """MISS only when the queue is empty while the timer runs."""
    m = Machine()
    m.load(
        assemble("hang: JMP AL, hang\n"),
        [{"per": 3.0, "phase": 0, "miss_policy": MissPolicy.FLAG}],
    )
    c = m.ctx[0]
    c.timer_running = True
    c.phase_left = 0
    for _ in range(10):
        m.step()
    assert c.miss


def test_stopped_timer_empty_fifo_is_idle():
    """Stopped timer with an empty queue is idle (no MISS)."""
    m = Machine()
    m.load(
        assemble(
            """
        idle: WAIT ev0
              PULL r0
              JMP AL, idle
        """
        ),
        [
            {
                "per": 8.0,
                "events": [{"kind": EventKind.HOST_DATA, "trap": False}],
                "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}],
            }
        ],
    )
    for _ in range(20):
        m.step()
    assert not m.ctx[0].miss
    assert m.ctx[0].waiting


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


def test_pin_edge_xfer_miss_stretch_holds_clk_lp():
    """After a pin-edge XFER drains, the next edge with empty queue stretches CLK_LP.

    Timed posts must start the timer even when tick source is pin-edge: MISS is
    gated on timer_run (docs rule 5), and stretch is how an I2C target holds SCL.
    """
    m = Machine()
    m.load(
        assemble(
            """
            LDI   r0, 0xA5
            XFER  r0, 1, out
            hang: JMP AL, hang
            """
        ),
        [
            {
                "per": 16.0,
                "tick_source": TickSource.PIN_EDGE,
                "tick_pin": 1,
                "tick_on_rise": False,
                "clk_en": False,
                "clk_lp": 1,
                "dout_lp": 0,
                "din_lp": 2,
                "miss_policy": MissPolicy.STRETCH,
                "pins": [
                    {"physical": 2, "mode": PinMode.OPENDRAIN, "idle": 1},
                    {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1},
                    {"physical": 5, "mode": PinMode.INPUT, "idle": 1},
                    {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
                ],
            }
        ],
    )
    # Square-wave phys0 (tick LP1) on falling edges after sync settle.
    for cy in range(40):
        bit = 1 if (cy // 2) % 2 else 0
        m.phys_ext = [bit, 0, 0, 0, 0, 0, 0, 0]
        m.step()
        if m.ctx[0].stretching:
            break
    assert m.ctx[0].timer_running, "timed XFER post must arm timer under pin-edge"
    assert m.ctx[0].stretching, "empty queue + pin tick + timer_run → MISS stretch"
    c = m.ctx[0]
    assert (c.drive_oe & (1 << 1)) and ((c.drive_val >> 1) & 1) == 0


def test_mfs_pc_on_miss_trap_returns_vector():
    """MFS PC after a MISS trap returns the miss vector."""
    # SET.T arms the timer; after it fires the queue is empty → MISS trap.
    # Vector 10: MFS r1, PC.
    img = [
        encode_set(True, False, 0x1, 0x1),  # 0: SET.T LP0=1 (starts timer)
        encode_jmp(JmpCond.AL, 1),  # 1: hang until MISS
        *[encode_jmp(JmpCond.AL, 2) for _ in range(8)],  # 2..9
        encode_mfs(1, Spr.PC),  # 10
        encode_jmp(JmpCond.AL, 11),
    ]
    cfg = {
        "per": 4.0,
        "phase": 0,
        "tick_source": TickSource.TIMER,
        "miss_policy": MissPolicy.TRAP,
        "miss_vector": 10,
        "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}],
        "events": [],
    }
    m = Machine()
    m.load(img, [cfg])
    for _ in range(20):
        m.step()
        if m.ctx[0].pc >= 10:
            break
    assert m.ctx[0].pc >= 10, m.ctx[0].pc
    assert m.ctx[0].regs[1] == 10, m.ctx[0].regs[1]
