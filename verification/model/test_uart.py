"""UART TX/RX ISS protocol checks."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, PinMode, TickSource, assemble
from checkers.uart import decode_uart_frame, falling_edges


def sample_uart_bits(levels: list[tuple[int, int]], per: int, start_cycle: int, nbits: int) -> list[int]:
    """Sample pin at mid-bit for nbits starting at start_cycle (start bit)."""
    bits = []
    for k in range(nbits):
        t = start_cycle + k * per + per // 2
        # find level at cycle t
        val = 1
        for cy, lv in levels:
            if cy <= t:
                val = lv
            else:
                break
        bits.append(val)
    return bits


def _uart_tx_cfg(per: float = 8.0):
    return {
        "per": per,
        "phase": 0,
        "tick_source": TickSource.TIMER,
        "msb_first": False,  # UART LSB first
        "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}],
        "events": [{"kind": EventKind.HOST_DATA}],
    }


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


def _uart_rx_cfg(per: float = 8.0):
    return {
        "per": per,
        "phase": int(per) // 2,
        "tick_source": TickSource.TIMER,
        "msb_first": False,
        # XFER in samples DOUT_LP (same pin as UART TX uses for out).
        "dout_lp": 0,
        "din_lp": 0,
        "pins": [
            {"physical": 0, "mode": PinMode.INPUT, "idle": 1},
        ],
        "events": [
            {"kind": EventKind.EDGE_FALL, "pin": 0, "latched": True},
            {"kind": EventKind.LEVEL_HIGH, "pin": 0},
        ],
    }


def _drive_uart_byte(m: Machine, byte: int, per: int, pin: int = 0) -> None:
    """Drive one 8N1 frame on phys_ext[pin], one level per cycle (LSB first)."""
    bits = [0]  # start
    for i in range(8):
        bits.append((byte >> i) & 1)
    bits.append(1)  # stop
    for b in bits:
        m.phys_ext[pin] = b
        for _ in range(per):
            m.step()


def test_uart_tx_byte_0x55():
    """uart_tx.asm emits 8N1 0x55 (ISS + UART checker)."""
    img = assemble((ROOT / "sw" / "programs" / "uart_tx.asm").read_text())
    m = Machine()
    m.load(img, [_uart_tx_cfg(8.0)])
    m.host_push(0x55, last=True)
    levels = []
    prev = 1
    for _ in range(200):
        m.step()
        cur = m.phys_drive[0] if m.phys_oe[0] else m.phys_ext[0]
        if cur != prev or not levels:
            levels.append((m.cycle, cur))
            prev = cur
    # Find first falling edge (start bit)
    start = None
    for i, (cy, lv) in enumerate(levels):
        if lv == 0 and (i == 0 or levels[i - 1][1] == 1):
            start = cy
            break
    assert start is not None, levels
    # Build dense level timeline
    dense = []
    val = 1
    li = 0
    for cy in range(0, start + 12 * 8):
        while li < len(levels) and levels[li][0] <= cy:
            val = levels[li][1]
            li += 1
        dense.append(val)
    # Sample start + 8 data + stop at bit centers
    per = 8
    bits = []
    for k in range(10):
        t = start + k * per + per // 2
        if t < len(dense):
            bits.append(dense[t])
    assert bits[0] == 0, bits  # start
    data = 0
    for i, b in enumerate(bits[1:9]):
        data |= b << i
    assert data == 0x55, bits
    assert bits[9] == 1, bits


def test_uart_tx_back_to_back():
    """Context enable: two frames with exact PER spacing; disabled ctx1 must not steal host bytes."""
    per = 8
    img = assemble((ROOT / "sw" / "programs" / "uart_tx.asm").read_text())
    m = Machine()
    m.load(img, [_uart_tx_cfg(float(per))])
    assert m.ctx[0].enabled and not m.ctx[1].enabled
    m.host_push(0x11)
    m.host_push(0x22, last=True)

    miss_while_timer = False
    trace = []
    for _ in range(400):
        m.step()
        cur = m.phys_drive[0] if m.phys_oe[0] else m.phys_ext[0]
        trace.append(cur)
        if m.ctx[0].timer_running and m.ctx[0].miss:
            miss_while_timer = True

    assert len(m.host_to_core) == 0
    assert m.ctx[1].regs[0] == 0  # ctx1 never pulled

    # First falling edge after reset idle is start of frame 0
    s0 = next(i for i in range(1, len(trace)) if trace[i - 1] == 1 and trace[i] == 0)
    s1 = s0 + 10 * per  # start + 8 data + stop, then next start
    assert s1 + 10 * per < len(trace)

    def decode_frame(start: int) -> int:
        bits = [trace[start + k * per + per // 2] for k in range(10)]
        assert bits[0] == 0 and bits[9] == 1, (start, bits)
        data = 0
        for i, b in enumerate(bits[1:9]):
            data |= b << i
        return data

    assert decode_frame(s0) == 0x11
    assert decode_frame(s1) == 0x22
    # Second start begins exactly one PER after first stop begins
    stop0 = s0 + 9 * per
    assert s1 == stop0 + per, (s0, stop0, s1)
    # No MISS while the timer is still producing the frames
    # (tick-WAIT may still set MISS after the final stop WAIT — allow only after last stop)
    last_stop_end = s1 + 10 * per
    early_miss = False
    m2 = Machine()
    m2.load(img, [_uart_tx_cfg(float(per))])
    m2.host_push(0x11)
    m2.host_push(0x22, last=True)
    for cy in range(last_stop_end):
        m2.step()
        if m2.ctx[0].miss and cy < last_stop_end - 1:
            early_miss = True
            break
    assert not early_miss
    _ = miss_while_timer


def test_uart_rx_back_to_back_per8():
    """LATCHED RX-fall + EVCLR after XFER: every byte received at PER=8.

    Soft WAIT tc=rearm applies on the start-edge completion cycle; wake latency
    only defers EVF/next insn, so mid-bit sample (PHASE=PER/2) still works at 8.
    """
    per = 8
    img = assemble((ROOT / "sw" / "programs" / "uart_rx.asm").read_text())
    m = Machine()
    m.load(img, [_uart_rx_cfg(float(per))])
    m.phys_ext[0] = 1
    for _ in range(8):
        m.step()

    payload = [0x55, 0x00, 0xFF, 0xA5]
    for b in payload:
        _drive_uart_byte(m, b, per)

    # Idle high while the last frame drains through MFS/PUSH.
    m.phys_ext[0] = 1
    for _ in range(per * 4):
        m.step()

    got = []
    while True:
        w = m.host_pop()
        if w is None:
            break
        got.append(w.data)
    assert got == payload, got
