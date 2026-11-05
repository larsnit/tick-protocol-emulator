"""WS2812 ISS protocol checks (ratio decode + datasheet ns windows)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, PinMode, assemble
from checkers.ws2812 import assert_ws2812_datasheet_ns, decode_ws2812_byte


def test_ws2812_msb_first_timing():
    """WS2812 encodes MSB first; bit high/low ratios match 2/1 vs 1/2 ticks."""
    per = 4
    img = assemble((ROOT / "sw" / "programs" / "ws2812.asm").read_text())
    m = Machine()
    m.load(
        img,
        [
            {
                "per": float(per),
                "phase": 0,
                "msb_first": True,
                "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0}],
                "events": [{"kind": EventKind.HOST_DATA}],
            }
        ],
    )
    m.host_push(0xA5, last=True)  # 10100101
    trace = []
    for _ in range(400):
        m.step()
        cur = m.phys_drive[0] if m.phys_oe[0] else 0
        trace.append(cur)
    assert decode_ws2812_byte(trace, per) == 0xA5
    assert not m.ctx[0].miss


def test_ws2812_datasheet_timing_ns():
    """With PER≈0.4 µs (20 cycles @ 50 MHz), T0H/T1H/T0L/T1L/reset meet datasheet ns."""
    # docs/isa.md §5.5: three ticks/bit, PER ≈ 0.4 µs at 50 MHz → PER=20 cycles.
    per = 20
    clk_ns = 20.0
    # 8 bits × 3 ticks × 20 + ≥50 µs reset (2500 cycles) + margin
    n_cyc = 8 * 3 * per + 2600
    img = assemble((ROOT / "sw" / "programs" / "ws2812.asm").read_text())
    m = Machine()
    m.load(
        img,
        [
            {
                "per": float(per),
                "phase": 0,
                "msb_first": True,
                "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0}],
                "events": [{"kind": EventKind.HOST_DATA}],
            }
        ],
    )
    m.host_push(0xA5, last=True)
    trace = []
    for _ in range(n_cyc):
        m.step()
        cur = m.phys_drive[0] if m.phys_oe[0] else 0
        trace.append(cur)
    assert assert_ws2812_datasheet_ns(
        trace, per, clk_ns=clk_ns, payload=0xA5
    ) == 0xA5
    assert not m.ctx[0].miss
