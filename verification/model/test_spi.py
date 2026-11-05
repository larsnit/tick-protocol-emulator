"""SPI target ISS protocol checks."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, MissPolicy, PinMode, TickSource, assemble


def _miso_level(m: Machine) -> int:
    return m.phys_drive[0] if m.phys_oe[0] else 0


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


def _spi_cfg_engine_clock():
    return {
        "tick_source": TickSource.PIN_EDGE,
        "tick_pin": 2,
        "tick_on_rise": True,  # ignored when clk_en (both edges)
        "msb_first": True,
        "miss_policy": 2,
        "default_byte": 0xFF,
        "clk_en": True,
        "cpol": False,  # SCLK idle low (mode 0)
        "cpha": False,  # sample on leading (rise), drive next on trailing (fall)
        "dout_lp": 0,
        "din_lp": 1,
        "clk_lp": 2,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ],
        "events": [
            {"kind": EventKind.EDGE_FALL, "pin": 3},
            {
                "kind": EventKind.EDGE_RISE,
                "pin": 3,
                "trap": True,
                "vector": 9,
            },
        ],
    }


def test_spi_target_engine_clock():
    """SPI target with clk_en: MISO changes on falling edge, stable at rising sample."""
    img = assemble((ROOT / "sw" / "programs" / "spi_target.asm").read_text())
    m = Machine()
    m.load(img, [_spi_cfg_engine_clock()])
    m.phys_ext[3] = 0  # CS low
    for _ in range(10):
        m.step()

    bits = []
    for _ in range(8):
        m.phys_ext[2] = 0  # falling = trailing for CPOL=0 → drive next / first setup
        miso_at_fall = None
        for cy in range(4):
            m.step()
            if cy == 2:
                miso_at_fall = _miso_level(m)
        miso_before_rise = _miso_level(m)
        m.phys_ext[2] = 1  # rising = leading / sample
        for cy in range(4):
            m.step()
            assert _miso_level(m) == miso_before_rise, (
                "MISO changed on sample (rising) edge",
                cy,
                miso_before_rise,
                _miso_level(m),
            )
        bits.append(miso_before_rise)
        assert miso_at_fall == miso_before_rise or miso_at_fall is None

    # Default byte 0xFF, MSB first
    value = 0
    for b in bits:
        value = (value << 1) | b
    assert value == 0xFF, bits
    assert m.ctx[0].under or m.ctx[0].pc >= 0


def test_spi_target_cpha0_pipelined_xfer_miso_aa_55():
    """Pipelined XFER must not clobber MISO mid-byte when the 2nd job is pending.

    Host FIFO [0xAA, 0x55]; sample MISO at each SCLK rise (period 8.5).
    """
    from tick import MissPolicy

    img = assemble((ROOT / "sw" / "programs" / "spi_target.asm").read_text())
    cfg = _spi_cfg_engine_clock()
    cfg["miss_policy"] = MissPolicy.SEND_DEFAULT
    cfg["per"] = 64.0

    period = 8.5
    half_target = period / 2.0
    mosi_bytes = [0xA5, 0x3C]
    n_bits = 16
    half_pat: list[int] = []
    acc = 0.0
    for i in range(n_bits * 2):
        want = half_target * (i + 1)
        n = max(1, int(want - acc + 1e-9))
        half_pat.append(n)
        acc += n

    ext: list[int] = []
    rise_idx: list[int] = []
    for _ in range(8):
        ext.append(0x08)  # CS high
    for _ in range(7):
        ext.append(0x00)  # CS low settle
    for bit_i in range(n_bits):
        by, bi = divmod(bit_i, 8)
        mosi = (mosi_bytes[by] >> (7 - bi)) & 1
        h0, h1 = half_pat[bit_i * 2], half_pat[bit_i * 2 + 1]
        for _ in range(h0):
            ext.append((mosi & 1) << 1)  # SCLK low
        rise_idx.append(len(ext))
        for _ in range(h1):
            ext.append(0x04 | ((mosi & 1) << 1))  # SCLK high
    for _ in range(24):
        ext.append(0x00)
    for _ in range(16):
        ext.append(0x08)

    m = Machine()
    m.load(img, [cfg])
    m.host_push(0xAA, last=False)
    m.host_push(0x55, last=True)
    bits: list[int] = []
    for cy, e in enumerate(ext):
        m.phys_ext = [(e >> p) & 1 for p in range(8)]
        m.step()
        if cy in rise_idx and len(bits) < 16:
            bits.append(m.phys_drive[0] & 1 if m.phys_oe[0] else 1)

    def pack(bs: list[int]) -> list[int]:
        out = []
        for i in range(2):
            v = 0
            for b in bs[i * 8 : (i + 1) * 8]:
                v = (v << 1) | b
            out.append(v & 0xFF)
        return out

    assert pack(bits) == [0xAA, 0x55], pack(bits)
