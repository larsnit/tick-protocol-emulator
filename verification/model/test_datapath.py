"""ALU, XFER, host FIFO SPR path, and same-cycle flag visibility."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, PinMode, TickSource, assemble
from tick import cfg as C
from tick.isa import *


ROOT = Path(__file__).resolve().parents[2]


def _cfg(**kw):
    base = {
        "per": 4.0,
        "phase": 0,
        "msb_first": False,
        "tick_source": TickSource.TIMER,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ],
    }
    base.update(kw)
    return base


def test_alu_sub_borrow_and_equality():
    """ALU SUB sets borrow into C and Z on equality."""
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [_cfg()])
    c = m.ctx[0]
    c.regs[0], c.regs[1] = 1, 2
    m._alu(c, AluFn.SUB, 0, 1)
    assert c.regs[0] == 0xFF and c.c and not c.z
    c.regs[0], c.regs[1] = 5, 5
    m._alu(c, AluFn.SUB, 0, 1)
    assert c.regs[0] == 0 and not c.c and c.z


def test_alu_cmp_flags_no_write():
    """ALU CMP sets flags without writing rd."""
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [_cfg()])
    c = m.ctx[0]
    c.regs[0], c.regs[1] = 3, 5
    m._alu(c, AluFn.CMP, 0, 1)
    assert c.regs[0] == 3 and c.c and not c.z


def test_alu_logic_clears_c_mov_clears_c():
    """AND/OR/XOR/MOV clear C."""
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [_cfg()])
    c = m.ctx[0]
    c.c = True
    c.regs[0], c.regs[1] = 0xF0, 0x0F
    m._alu(c, AluFn.AND, 0, 1)
    assert c.regs[0] == 0 and not c.c and c.z
    c.c = True
    c.regs[0], c.regs[1] = 1, 2
    m._alu(c, AluFn.MOV, 0, 1)
    assert c.regs[0] == 2 and not c.c


def test_alu_shr_carry():
    """SHR shifts the low bit into C."""
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [_cfg()])
    c = m.ctx[0]
    c.regs[0] = 0x05
    m._alu(c, AluFn.SHR, 0, 0)
    assert c.regs[0] == 0x02 and c.c and not c.z


def test_ecfg_alias_rw():
    """ECFG SPR read/write alias matches."""
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [_cfg()])
    c = m.ctx[0]
    m._write_spr(c, Spr.ECFG, 0x0F)
    assert c.ecfg_msb_first and c.ecfg_clk_en and c.ecfg_cpha and c.ecfg_cpol
    assert m._read_spr(c, Spr.ECFG) == 0x0F
    m._write_spr(c, Spr.ECFG, 0xF0)  # high bits ignored
    assert m._read_spr(c, Spr.ECFG) == 0x00


def test_pull_nb_under_default():
    """PULL.NB uses DEFAULT when the host FIFO is empty."""
    m = Machine()
    m.load(
        assemble(
            """
            PULL.NB r0
            hang: JMP AL, hang
            """
        ),
        [_cfg(default_byte=0xA5)],
    )
    m.step()
    assert m.ctx[0].regs[0] == 0xA5
    assert m.ctx[0].under
    assert not m.ctx[0].last and not m.ctx[0].cmd


def test_overrun_on_second_xfer():
    """Second XFER while the queue is full sets OVERRUN."""
    m = Machine()
    m.load(
        assemble(
            """
            LDI r0, 0x55
            XFER r0, 2, out
            XFER r0, 2, out
            hang: JMP AL, hang
            """
        ),
        [_cfg(per=2.0)],
    )
    for _ in range(40):
        m.step()
        if m.ctx[0].overrun:
            break
    assert m.ctx[0].overrun
    assert m.ctx[0].result_valid


def test_mts_pc_computed_jump():
    """MTS PC performs a computed jump."""
    m = Machine()
    m.load(
        assemble(
            """
            LDI r0, 4
            MTS PC, r0
            hang: JMP AL, hang
            nop0: ALU MOV r0, r0
            here: SET lp0=1
            loop: JMP AL, loop
            """
        ),
        [_cfg()],
    )
    for _ in range(8):
        m.step()
        if m.phys_oe[0] and m.phys_drive[0]:
            break
    assert m.phys_oe[0] and m.phys_drive[0]
    assert m.ctx[0].pc in (4, 5)


def test_id_value():
    """MFS ID returns the expected constant."""
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [_cfg()])
    assert m._read_spr(m.ctx[0], Spr.ID) == ID_VALUE


def test_evclr_stub_reads_zero_without_latch():
    """EVCLR reads 0 without a latch side-effect."""
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [_cfg()])
    assert m._read_spr(m.ctx[0], Spr.EVCLR) == 0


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


def test_xfer_out_width_limit():
    """XFER width limits: out/both capped at 8; in may be 9–16."""
    import pytest
    from tick.isa import encode_xfer, XferMode

    encode_xfer(0, 8, XferMode.OUT)
    encode_xfer(0, 9, XferMode.IN)
    with pytest.raises(ValueError):
        encode_xfer(0, 9, XferMode.OUT)
    with pytest.raises(ValueError):
        encode_xfer(0, 9, XferMode.BOTH)


def test_mfs_rx_always_sets_c_from_bit8():
    """MFS RX always does C := result[8], even when high bits are zero."""
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [{"per": 8.0}])
    c = m.ctx[0]
    c.result = 0x0055
    c.result_valid = True
    c.c = True  # sticky wrong value must be overwritten
    from tick.isa import Spr

    val = m._read_spr(c, Spr.RX)
    assert val == 0x55
    assert c.c is False

    c.result = 0x0155
    c.result_valid = True
    val = m._read_spr(c, Spr.RX)
    assert val == 0x55
    assert c.c is True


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


def test_jmp_sees_same_cycle_wait_and_in_t_flags():
    """JMP TK after WAIT tick and JMP C after IN.T see same-cycle updates."""
    cfg = {
        "per": 4.0,
        "pins": [
            {"physical": 0, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 0},
        ],
    }
    src = """
    WAIT tick
    JMP TK, got_tk
    bad_tk: JMP AL, bad_tk
    got_tk:
    IN.T lp0
    JMP C, got_c
    bad_c: JMP AL, bad_c
    got_c: SET lp2=1
    hang: JMP AL, hang
    """
    m = Machine()
    m.load(assemble(src), [cfg])
    for _ in range(80):
        m.phys_ext = [1, 0, 0, 0, 0, 0, 0, 0]
        m.step()
        if m.phys_oe[2] and m.phys_drive[2]:
            break
    assert m.phys_oe[2] and m.phys_drive[2]
