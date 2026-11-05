"""Tick grid, WAIT-tick rules, and pin read-back / input-visibility latency."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, PinMode, TickSource, assemble
from tick.isa import *


def _cfg_out():
    return {
        "per": 8.0,
        "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}],
    }


def _cfg_in():
    return {
        "pins": [{"physical": 0, "mode": PinMode.INPUT, "idle": 0}],
    }


def test_own_output_visible_at_readback_latency():
    """SET in cycle N: first IN that sees the new level is in cycle N+READBACK_LATENCY."""
    assert READBACK_LATENCY == 3
    # SET once, then a chain of IN; first JMP C to 'seen' when C=0 (we drove 0).
    # Idle is 1; SET lp0=0.
    lines = ["SET lp0=0"]
    for i in range(READBACK_LATENCY + 2):
        lines.append("IN lp0")
        lines.append(f"JMP NC, seen{i}")  # C clear means saw 0
    for i in range(READBACK_LATENCY + 2):
        lines.append(f"seen{i}: JMP AL, hang")
    lines.append("hang: JMP AL, hang")
    m = Machine()
    m.load(assemble("\n".join(lines)), [_cfg_out()])

    # Record which 'seen' label we hit by watching PC after each cycle.
    # Simpler API: after each step, sample what IN would see.
    m2 = Machine()
    m2.load(assemble("SET lp0=0\nhang: JMP AL, hang\n"), [_cfg_out()])
    first = None
    for cy in range(READBACK_LATENCY + 3):
        m2.step()
        # Observation point: value available to logic *during* this completed cycle
        # equals sync1 after the step's sync update — same as IN would sample if issued here.
        # For cycle index: instruction SET executed in cycle 0.
        if m2._logical_in(m2.ctx[0], 0) == 0 and first is None:
            first = cy
    assert first == READBACK_LATENCY, (
        f"own output visible at cycle {first}, expected {READBACK_LATENCY} "
        f"(SET in cycle 0)"
    )


def test_external_pin_visible_after_two_sync_flops():
    """External change during cycle M is first visible to logic in cycle M+2."""
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [_cfg_in()])
    # Settle high
    m.phys_ext[0] = 1
    for _ in range(4):
        m.step()
    assert m._logical_in(m.ctx[0], 0) == 1

    # Change during cycle M: we alter phys_ext mid-window, then complete cycle M.
    # Model: change is present when cycle M's sync samples at the start of M+1
    # after the change occurred during M. Equivalent: set before step M, but the
    # architectural claim is visible in M+2 relative to change cycle M.
    # Operationalize: after settling, set ext=0, then the next step is cycle M
    # (change coincided with entering M). First sync sample of 0 is at start of M;
    # visible in sync1 after 2 flops → during cycle M+1 if sampled at start...
    # Spec: "change during cycle M … visible in cycle M+2".
    # Implementation: record change_cycle = current cycle, apply ext, step until seen.
    M = m.cycle
    m.phys_ext[0] = 0
    first = None
    for _ in range(5):
        m.step()
        if m._logical_in(m.ctx[0], 0) == 0 and first is None:
            first = m.cycle - 1  # cycle index of the step that just completed
    assert first == M + 2, (
        f"external change at M={M} visible at cycle {first}, expected {M + 2}"
    )


def _settle_and_fall(glitch: bool) -> tuple[Machine, int]:
    cfg = {
        "per": 8.0,
        "dout_lp": 2,
        "din_lp": 0,
        "pins": [
            {"physical": 0, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": glitch},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": glitch},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
        ],
        "events": [
            {"kind": EventKind.LEVEL_LOW, "pin": 0},
            {"kind": EventKind.LEVEL_HIGH, "pin": 0},
            {"kind": EventKind.EDGE_FALL, "pin": 0},
            {"kind": EventKind.EDGE_RISE, "pin": 0},
            # replaced below — only 4 selectors; rebuild per check
        ],
    }
    # Four selectors covering level/edge/qualified/latched edge.
    cfg["events"] = [
        {"kind": EventKind.LEVEL_LOW, "pin": 0},
        {"kind": EventKind.EDGE_FALL, "pin": 0},
        {"kind": EventKind.EDGE_FALL, "pin": 0, "latched": True},
        {"kind": EventKind.QUAL_FALL_WHILE_HIGH, "pin": 0, "qual_pin": 1},
    ]
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [cfg])
    m.phys_ext = [1] * 8
    for _ in range(6):
        m.step()
    M = m.cycle
    m.phys_ext[0] = 0  # fall during cycle M; pin1 stays high for qualified
    return m, M


def _first_deltas(glitch: bool) -> dict[str, int]:
    m, M = _settle_and_fall(glitch)
    first: dict[str, int] = {}
    for _ in range(8):
        m.step()
        d = (m.cycle - 1) - M
        if "IN" not in first and m._logical_in(m.ctx[0], 0) == 0:
            first["IN"] = d
        if "LEVEL_LOW" not in first and m._event_active(m.ctx[0], 0):
            first["LEVEL_LOW"] = d
        if "EDGE_FALL" not in first and m._event_active(m.ctx[0], 1):
            first["EDGE_FALL"] = d
        if "LATCHED_PEND" not in first and (m.ctx[0].ev_pending & (1 << 2)):
            first["LATCHED_PEND"] = d
        if "QUAL_FALL" not in first and m._event_active(m.ctx[0], 3):
            first["QUAL_FALL"] = d
    return first


def test_external_fall_visible_m_plus_2_no_glitch():
    """All pin consumers see an external change at M+2 with the glitch filter off."""
    assert READBACK_LATENCY == 3
    expect = 2
    got = _first_deltas(False)
    for name, d in got.items():
        assert d == expect, f"{name}: visible at M+{d}, expected M+{expect}"


def test_external_fall_visible_m_plus_3_with_glitch():
    """Glitch filter (3-sample majority after sync) adds one cycle → M+3."""
    expect = 3
    got = _first_deltas(True)
    for name, d in got.items():
        assert d == expect, f"{name}: visible at M+{d}, expected M+{expect}"


def test_level_high_and_edge_rise_same_path():
    """Rise consumers share the same M+2 path as fall/IN."""
    cfg = {
        "pins": [
            {"physical": 0, "mode": PinMode.INPUT, "idle": 0},
        ],
        "events": [
            {"kind": EventKind.LEVEL_HIGH, "pin": 0},
            {"kind": EventKind.EDGE_RISE, "pin": 0},
            {"kind": EventKind.EDGE_RISE, "pin": 0, "latched": True},
            {"kind": EventKind.QUAL_RISE_WHILE_HIGH, "pin": 0, "qual_pin": 0},
        ],
    }
    # qual_pin == pin: rise-while-high on same pin is vacuous for qual high-after-rise;
    # use pin1 as qual held high instead.
    cfg["pins"].append({"physical": 1, "mode": PinMode.INPUT, "idle": 1})
    cfg["events"][3] = {
        "kind": EventKind.QUAL_RISE_WHILE_HIGH,
        "pin": 0,
        "qual_pin": 1,
    }
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [cfg])
    m.phys_ext = [0, 1] + [1] * 6
    for _ in range(6):
        m.step()
    M = m.cycle
    m.phys_ext[0] = 1
    first: dict[str, int] = {}
    for _ in range(6):
        m.step()
        d = (m.cycle - 1) - M
        if "IN" not in first and m._logical_in(m.ctx[0], 0) == 1:
            first["IN"] = d
        if "LEVEL_HIGH" not in first and m._event_active(m.ctx[0], 0):
            first["LEVEL_HIGH"] = d
        if "EDGE_RISE" not in first and m._event_active(m.ctx[0], 1):
            first["EDGE_RISE"] = d
        if "LATCHED" not in first and (m.ctx[0].ev_pending & 4):
            first["LATCHED"] = d
        if "QUAL_RISE" not in first and m._event_active(m.ctx[0], 3):
            first["QUAL_RISE"] = d
    for name, d in first.items():
        assert d == 2, f"{name}: M+{d}, expected M+2"


def test_oe_clear_then_restore_edge_not_early():
    """After SET.E clears OE, re-enable must not invent an early rise in sync."""
    img = [
        encode_set(False, True, 0x1, 0x1),  # OE on
        encode_set(False, True, 0x1, 0x0),  # OE off
        encode_set(False, True, 0x1, 0x1),  # OE on again (idle restore class)
    ]
    cfg = {
        "per": 8.0,
        "tick_source": TickSource.TIMER,
        "miss_policy": MissPolicy.FLAG,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": False},
        ],
        "events": [
            {"kind": EventKind.EDGE_RISE, "pin": 0, "trap": True, "vector": 0},
        ],
    }
    m = Machine()
    m.phys_ext = [0] * 8
    m.load(img, [cfg])
    # Run past OE restore; EDGE_RISE may fire once sync sees 0→1, but not
    # before READBACK_LATENCY after the re-enable instruction.
    edges = []
    for cy in range(12):
        pre = m.ctx[0].pc
        m.step()
        if m.ctx[0].pc == 0 and pre != 0:
            edges.append(cy)
    # First rise visibility: OE re-enable at cy2 → own_d gets 1 next sample →
    # sync depth 2 → edge around cy5+, never at cy2/3.
    assert not any(e < 4 for e in edges), edges


ROOT = Path(__file__).resolve().parents[2]


def test_tick_spacing_integer_period():
    """Timer ticks at integer PER spacing."""
    m = Machine()
    m.load(
        assemble("hang: JMP AL, hang\n"),
        [{"per": 5.0, "phase": 0, "tick_source": TickSource.TIMER}],
    )
    c = m.ctx[0]
    c.timer_running = True
    c.phase_left = 0
    tick_cycles = []
    for i in range(40):
        will = False
        if c.timer_running and c.phase_left == 0:
            will = (c.accum + (1 << 4)) >= c.per_fp
        elif c.timer_running and c.phase_left == 1:
            will = True
        m.step()
        if will:
            tick_cycles.append(i)
    deltas = [b - a for a, b in zip(tick_cycles, tick_cycles[1:])]
    assert deltas and all(d == 5 for d in deltas), (tick_cycles, deltas)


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


def test_kth_timed_op_padding_sweep():
    """Path-independence: padding must not reorder edges while posts stay ahead of the drain.

    Single-context ISS matches RTL queue_order_sweep: clean 8-cycle grid for
    k=0..14; first late-post / MISS break at k=15 (not k=7).
    """
    per = 8.0
    ref_deltas = None
    for k in range(0, 15):
        nops = "\n".join(["ALU MOV r0, r0"] * k)
        src = f"SET.T tx=0\n{nops}\nSET.T tx=1\nSET.T tx=0\nSET.T tx=1\nhang: JMP AL, hang\n"
        edges, miss_cy = _run_edge_sweep(src, per=per)
        assert len(edges) == 4, (k, edges)
        assert [e[1] for e in edges] == [0, 1, 0, 1], (k, edges)
        assert all(b[0] - a[0] == int(per) for a, b in zip(edges, edges[1:])), (k, edges)
        assert miss_cy is None or miss_cy > edges[-1][0], (k, miss_cy, edges)
        deltas = [e[0] - edges[0][0] for e in edges]
        if ref_deltas is None:
            ref_deltas = deltas
        else:
            assert deltas == ref_deltas, (k, edges, ref_deltas)

    # k=15 is the first late-post break (same k as RTL).
    nops = "\n".join(["ALU MOV r0, r0"] * 15)
    src = f"SET.T tx=0\n{nops}\nSET.T tx=1\nSET.T tx=0\nSET.T tx=1\nhang: JMP AL, hang\n"
    edges15, miss15 = _run_edge_sweep(src, per=per)
    assert miss15 is not None, edges15
    assert edges15[0][0] + int(per) not in [e[0] for e in edges15[1:]], edges15
    assert edges15[1][0] - edges15[0][0] == 2 * int(per), edges15


def test_kth_timed_op_branching_paths():
    """Path-independence: unequal path lengths into the same timed posts still hit the tick grid."""
    src_a = """
        LDI r0, 1
        JMP NZ, burst
        ALU MOV r0, r0
    burst:
        SET.T tx=0
        SET.T tx=1
        SET.T tx=0
        SET.T tx=1
        hang: JMP AL, hang
    """
    src_b = """
        LDI r0, 0
        JMP NZ, burst
        ALU MOV r0, r0
        ALU MOV r0, r0
        ALU MOV r0, r0
        ALU MOV r0, r0
        ALU MOV r0, r0
    burst:
        SET.T tx=0
        SET.T tx=1
        SET.T tx=0
        SET.T tx=1
        hang: JMP AL, hang
    """
    per = 8.0
    ea, _ = _run_edges(src_a, per=per)
    eb, _ = _run_edges(src_b, per=per)
    assert len(ea) == 4 and len(eb) == 4, (ea, eb)
    assert [e[1] for e in ea] == [0, 1, 0, 1]
    assert [e[1] for e in eb] == [0, 1, 0, 1]
    assert all(b[0] - a[0] == int(per) for a, b in zip(ea, ea[1:]))
    assert all(b[0] - a[0] == int(per) for a, b in zip(eb, eb[1:]))


def test_late_post_miss_and_shift():
    """Path-independence: posting after the tick has passed sets MISS; edge stays on the grid."""
    src = """
        SET.T tx=0
        ALU MOV r0, r0
        ALU MOV r0, r0
        ALU MOV r0, r0
        ALU MOV r0, r0
        ALU MOV r0, r0
        ALU MOV r0, r0
        ALU MOV r0, r0
        ALU MOV r0, r0
        ALU MOV r0, r0
        SET.T tx=1
        hang: JMP AL, hang
    """
    per = 4.0
    edges, m = _run_edges(src, per=per, cycles=80)
    assert m.ctx[0].miss
    assert len(edges) >= 2
    assert (edges[1][0] - edges[0][0]) % int(per) == 0
    assert edges[1][0] - edges[0][0] >= 2 * int(per)


def test_wait_tick_is_timed_op_no_miss_after_stop():
    """Tick-consuming WAIT occupies a queue slot; stop-bit WAIT consumes its tick (no MISS)."""
    src = """
        SET.T tx=0
        SET.T tx=1
        WAIT  tick, stop
        hang: JMP AL, hang
    """
    per = 8.0
    edges, m = _run_edges(src, per=per, cycles=80)
    assert len(edges) == 2
    assert edges[1][0] - edges[0][0] == int(per)
    # After the WAIT consumes the tick following the second SET, timer is stopped.
    assert not m.ctx[0].timer_running
    assert not m.ctx[0].miss
    assert m.ctx[0].evf & 0x10


def test_wait_tick_between_sets_takes_middle_tick():
    """SET.T; tick-WAIT; SET.T — three timed ops on three consecutive ticks."""
    src = """
        SET.T tx=0
        WAIT  tick
        SET.T tx=1
        hang: JMP AL, hang
    """
    per = 8.0
    edges, m = _run_edges(src, per=per, cycles=80)
    assert len(edges) == 2
    # Middle WAIT consumed a tick, so edges are 2*PER apart.
    assert edges[1][0] - edges[0][0] == 2 * int(per), edges


def test_wait_timeout_event_first():
    """WAIT ev0|tick — host data before timeout dequeues wait; no MISS on that tick."""
    src = """
        WAIT  ev0|tick, stop
        LDI   r0, 0xA5
        hang: JMP AL, hang
    """
    m = Machine()
    m.load(
        assemble(src),
        [
            {
                "per": 8.0,
                "phase": 0,
                "tick_source": TickSource.TIMER,
                "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}],
                "events": [{"kind": EventKind.HOST_DATA}],
            }
        ],
    )
    c = m.ctx[0]
    # Let WAIT post and timer start; push host data before first tick.
    for _ in range(3):
        m.step()
    assert c.waiting
    assert c.timed_active is not None and c.timed_active.kind == "wait"
    m.host_push(0x11)
    for _ in range(4):
        m.step()
        if not c.waiting:
            break
    assert not c.waiting
    assert c.regs[0] == 0xA5
    assert c.evf & 0x01
    assert not (c.evf & 0x10)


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
