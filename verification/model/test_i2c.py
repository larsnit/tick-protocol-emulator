"""I2C target ISS protocol checks."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, MissPolicy, PinMode, TickSource, assemble
from checkers.i2c import (
    i2c_clock_byte_msb, i2c_idle, i2c_start, i2c_stop,
    i2c_clock_in_byte_msb, i2c_master_ack, i2c_master_nack,
    _SCL_PHASE, _set_sda_scl,
)


def _sda_level(m: Machine) -> int:
    if m.phys_oe[0] and not (m.phys_drive[0] & 1):
        return 0
    return 1


def _pin_trace(m: Machine, n: int) -> list[int]:
    trace = []
    for _ in range(n):
        m.step()
        cur = m.phys_drive[0] if m.phys_oe[0] else m.phys_ext[0]
        trace.append(cur)
    return trace


def _falling_edges(trace: list[int]) -> list[int]:
    return [i for i in range(1, len(trace)) if trace[i - 1] == 1 and trace[i] == 0]


def _rising_edges(trace: list[int]) -> list[int]:
    return [i for i in range(1, len(trace)) if trace[i - 1] == 0 and trace[i] == 1]


def _i2c_cfg():
    return {
        "tick_source": TickSource.PIN_EDGE,
        "tick_pin": 1,
        "tick_on_rise": True,
        "msb_first": True,
        "miss_policy": 3,
        "pins": [
            {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1},
            {"physical": 1, "mode": PinMode.OPENDRAIN, "idle": 1},
        ],
        "events": [
            {"kind": EventKind.QUAL_FALL_WHILE_HIGH, "pin": 0, "qual_pin": 1},
            {
                "kind": EventKind.QUAL_RISE_WHILE_HIGH,
                "pin": 0,
                "qual_pin": 1,
                "trap": True,
                "vector": 0,
            },
        ],
    }


def _i2c_cfg_engine_clock():
    """I2C target with engine clock: both SCL edges are ticks; CPOL=1, CPHA=1.

    CPHA=1 drives DOUT on the leading (falling) edge so SDA changes while SCL
    is low — required so STOP is not falsely detected mid-byte.
    """
    cfg = _i2c_cfg()
    cfg.update(
        {
            "clk_en": True,
            "cpol": True,   # SCL idle high
            "cpha": True,   # drive on leading (fall), sample on trailing (rise)
            "dout_lp": 0,
            "din_lp": 0,
            "clk_lp": 1,
            "tick_pin": 1,
        }
    )
    return cfg


def test_i2c_target_address_ack():
    """I2C target ACKs matching address 0x28 write."""
    from checkers.i2c import i2c_clock_byte_msb, i2c_idle, i2c_start

    img = assemble((ROOT / "sw" / "programs" / "i2c_target.asm").read_text())
    m = Machine()
    m.load(
        img,
        [
            {
                "tick_source": TickSource.PIN_EDGE,
                "tick_pin": 1,
                "tick_on_rise": True,
                "msb_first": True,
                "miss_policy": 3,  # STRETCH
                "pins": [
                    {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1},  # SDA
                    {"physical": 1, "mode": PinMode.OPENDRAIN, "idle": 1},  # SCL
                ],
                "events": [
                    {
                        "kind": EventKind.QUAL_FALL_WHILE_HIGH,
                        "pin": 0,
                        "qual_pin": 1,
                    },
                    {
                        "kind": EventKind.QUAL_RISE_WHILE_HIGH,
                        "pin": 0,
                        "qual_pin": 1,
                        "trap": True,
                        "vector": 0,
                    },
                ],
            }
        ],
    )
    i2c_idle(m, 8)
    i2c_start(m)
    # Allow WAIT to complete after sync
    for _ in range(8):
        m.step()
    ack = i2c_clock_byte_msb(m, 0x50, sample_ack=True)
    assert ack == 0, f"expected ACK, got NACK (pc={m.ctx[0].pc} miss={m.ctx[0].miss})"


def test_i2c_rw_saved_before_address_mask():
    """R/W bit must be copied out before AND 0xfe (assembly order)."""
    src = (ROOT / "sw" / "programs" / "i2c_target.asm").read_text().splitlines()
    # Find MFS RX then require MOV r3,r0 before AND with 0xfe
    body = "\n".join(ln.split(";")[0] for ln in src)
    mfs = body.lower().index("mfs")
    mov = body.lower().index("mov r3", mfs)
    and_ = body.lower().index("and r0", mov)
    assert mfs < mov < and_


def test_i2c_target_read_path_engine_clock():
    """Read path with clk_en: data byte, host NACK (last), STOP.

    Address ACK is the target's ACK; host NACKs the (last) data byte. STOP trap
    stays enabled. SDA must only change on the falling (drive) edge.
    """
    from checkers.i2c import (
        _SCL_PHASE,
        i2c_clock_byte_msb,
        i2c_idle,
        i2c_master_nack,
        i2c_start,
        i2c_stop,
        _set_sda_scl,
    )

    img = assemble((ROOT / "sw" / "programs" / "i2c_target.asm").read_text())
    m = Machine()
    m.load(img, [_i2c_cfg_engine_clock()])
    m.host_push(0xC3, last=True)
    i2c_idle(m, 8)
    i2c_start(m)
    for _ in range(8):
        m.step()
    ack = i2c_clock_byte_msb(m, 0x51, sample_ack=True)
    assert ack == 0, (m.ctx[0].pc, m.ctx[0].regs)
    for _ in range(40):
        m.step()
        ta = m.ctx[0].timed_active
        if ta and ta.kind == "xfer" and ta.job and ta.job.mode == 0 and ta.job.n_bits == 8:
            break

    value = 0
    for _ in range(8):
        _set_sda_scl(m, 1, 0)
        sda_low_phase = None
        for cy in range(_SCL_PHASE):
            m.step()
            if cy == _SCL_PHASE // 2:
                sda_low_phase = _sda_level(m)
        sda_before_rise = _sda_level(m)
        _set_sda_scl(m, 1, 1)
        for cy in range(_SCL_PHASE):
            m.step()
            assert _sda_level(m) == sda_before_rise, (
                "SDA changed on/after SCL rise (sample edge)",
                cy,
                sda_before_rise,
                _sda_level(m),
            )
        bit = sda_before_rise
        value = (value << 1) | bit
        assert sda_low_phase == bit or sda_low_phase is None
        _set_sda_scl(m, 1, 0)
        for _ in range(_SCL_PHASE):
            m.step()

    assert value == 0xC3, (value, m.ctx[0].pc)
    i2c_master_nack(m)
    i2c_stop(m)
    for _ in range(16):
        m.step()
    assert m.ctx[0].pc in (0, 1)
    assert m.ctx[0].waiting or m.ctx[0].pc == 0
    assert m.ctx[0].evf & 0x02
