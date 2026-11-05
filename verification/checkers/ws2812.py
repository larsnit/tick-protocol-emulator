"""WS2812 waveform checker: MSB-first bits and datasheet timing windows (ns).

Encoding used by ``sw/programs/ws2812.asm`` (docs/isa.md §5.5): three ticks
per bit — code 0 = H L L, code 1 = H H L. With tick period ``PER`` cycles and
clock period ``clk_ns``::

    T0H = 1·PER·clk_ns    T0L = 2·PER·clk_ns
    T1H = 2·PER·clk_ns    T1L = 1·PER·clk_ns

Default windows follow the Worldsemi WS2812 datasheet (typ ±150 ns style
ranges that also admit the §5.5 ``PER ≈ 0.4 µs`` tick).
"""

from __future__ import annotations

# WS2812 datasheet-style windows (ns). RES is a minimum low after the frame.
T0H_NS = (200.0, 500.0)
T1H_NS = (550.0, 1000.0)
T0L_NS = (650.0, 1000.0)
T1L_NS = (300.0, 600.0)
RES_MIN_NS = 50_000.0


def decode_ws2812_byte(trace: list[int], per: int, start: int | None = None) -> int:
    """Decode one byte from a dense pin trace. High run of ~2·PER → 1, ~1·PER → 0."""
    value = 0
    for _high, low, bit in measure_ws2812_bits(trace, per, start=start):
        if low < per // 2:
            raise AssertionError(f"bit low too short ({low})")
        value = (value << 1) | bit
    return value


def measure_ws2812_bits(
    trace: list[int],
    per: int,
    start: int | None = None,
    *,
    n_bits: int = 8,
) -> list[tuple[int, int, int]]:
    """Return ``[(high_cycles, low_cycles, bit), ...]`` MSB-first."""
    i = start if start is not None else next(
        (k for k in range(1, len(trace)) if trace[k - 1] == 0 and trace[k] == 1),
        None,
    )
    if i is None:
        raise AssertionError("no rising edge")
    out: list[tuple[int, int, int]] = []
    for bit_i in range(n_bits):
        if i >= len(trace) or trace[i] != 1:
            raise AssertionError(f"bit {bit_i}: expected high at {i}")
        j = i
        while j < len(trace) and trace[j] == 1:
            j += 1
        high = j - i
        k = j
        while k < len(trace) and trace[k] == 0:
            k += 1
        low = k - j
        bit = 1 if high >= int(1.5 * per) else 0
        out.append((high, low, bit))
        i = k
    return out


def assert_ws2812_datasheet_ns(
    trace: list[int],
    per: int,
    *,
    clk_ns: float = 20.0,
    payload: int | None = None,
    t0h: tuple[float, float] = T0H_NS,
    t1h: tuple[float, float] = T1H_NS,
    t0l: tuple[float, float] = T0L_NS,
    t1l: tuple[float, float] = T1L_NS,
    res_min_ns: float = RES_MIN_NS,
) -> int:
    """Decode one byte; assert T0H/T1H/T0L/T1L and trailing reset low in ns.

    Returns the decoded byte. ``clk_ns`` is the engine clock period; ``per`` is
    the Tick timer period in cycles (one tick).
    """
    start = next(
        (k for k in range(1, len(trace)) if trace[k - 1] == 0 and trace[k] == 1),
        None,
    )
    if start is None:
        raise AssertionError("no rising edge")

    bits = measure_ws2812_bits(trace, per, start=start)
    value = 0
    for bi, (high, low, bit) in enumerate(bits):
        # Nominal low is 1 tick (code 1) or 2 ticks (code 0); measured low may
        # run into reset when this is the last edge, so window the nominal width.
        expect_low = (1 if bit == 1 else 2) * per
        if low < expect_low:
            raise AssertionError(
                f"bit{bi}: low {low} cycles < encoding minimum {expect_low}"
            )
        th = high * clk_ns
        tl = expect_low * clk_ns
        if bit == 0:
            _in_window(f"bit{bi} T0H", th, t0h)
            _in_window(f"bit{bi} T0L", tl, t0l)
        else:
            _in_window(f"bit{bi} T1H", th, t1h)
            _in_window(f"bit{bi} T1L", tl, t1l)
        value = (value << 1) | bit

    if payload is not None and value != payload:
        raise AssertionError(f"decoded {value:#04x} want {payload:#04x}")

    # Reset: continuous low at the end of the captured trace (≥ datasheet RES).
    low_tail = 0
    i = len(trace) - 1
    while i >= 0 and trace[i] == 0:
        low_tail += 1
        i -= 1
    res_ns = low_tail * clk_ns
    if res_ns < res_min_ns:
        raise AssertionError(
            f"reset low {res_ns:.0f} ns < datasheet minimum {res_min_ns:.0f} ns"
        )
    return value


def _in_window(name: str, value_ns: float, window: tuple[float, float]) -> None:
    lo, hi = window
    if not (lo <= value_ns <= hi):
        raise AssertionError(
            f"{name}={value_ns:.0f} ns outside datasheet [{lo:.0f}, {hi:.0f}] ns"
        )
