"""UART 8N1: a sender model with baud error, and a line checker.

8N1 frame (spec): idle high; start bit 0; 8 data bits LSB first; stop bit 1.
Bit time = 1/baud. Back-to-back frames: the next start bit begins right at the
end of the stop bit. A break holds the line low for more than one frame; a
framing error is a frame whose stop bit is 0.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Union

from .harness import at_cycle

Item = Union[int, tuple]


@dataclass
class SentFrame:
    data: int
    start: float  # time of the start-bit falling edge (cycles)
    bit: float  # bit time used for this frame (cycles)
    kind: str = "data"  # data | ferr | break

    def mid(self, k: int) -> float:
        """Middle of bit k (0 = start bit, 1..8 data, 9 stop)."""
        return self.start + (k + 0.5) * self.bit


@dataclass
class UartSender:
    """Drives ``pin`` push-pull. ``items``: a byte, ("ferr", byte) for a frame
    with a 0 stop bit, ("break", n_bits) for a low line of n bit times, or
    ("gap", n_bits) for idle. Bit time = ``bit`` cycles (already including any
    baud error). Edges fall at ``start + k * bit`` in the sender's time; the
    chip samples them at c + phase."""

    pin: int
    bit: float
    items: list[Item]
    start: float = 10.0
    phase: float = 0.0
    frames: list[SentFrame] = field(default_factory=list)
    _edges: list[tuple[int, int]] = field(default_factory=list)  # (cycle, level)

    def __post_init__(self) -> None:
        t = self.start
        segs: list[tuple[float, int]] = []
        for it in self.items:
            if isinstance(it, int):
                bits = [0] + [(it >> i) & 1 for i in range(8)] + [1]
                self.frames.append(SentFrame(it & 0xFF, t, self.bit))
            elif it[0] == "ferr":
                bits = [0] + [(it[1] >> i) & 1 for i in range(8)] + [0]
                self.frames.append(SentFrame(it[1] & 0xFF, t, self.bit, "ferr"))
            elif it[0] == "break":
                bits = [0] * it[1]
                self.frames.append(SentFrame(0, t, self.bit, "break"))
            elif it[0] == "gap":
                bits = [1] * it[1]
            else:
                raise ValueError(it)
            for b in bits:
                segs.append((t, b))
                t += self.bit
        segs.append((t, 1))
        self.end = t
        level = 1
        for ts, b in segs:
            if b != level:
                self._edges.append((at_cycle(ts, self.phase), b))
                level = b

    def level_at(self, c: int) -> int:
        lvl = 1
        for ec, b in self._edges:
            if ec > c:
                break
            lvl = b
        return lvl

    def drive(self, c: int) -> dict[int, int]:
        return {self.pin: self.level_at(c)}

    def observe(self, c, level, out, oe) -> None:
        pass


@dataclass
class RxFrame:
    data: int
    start: int  # cycle of the falling edge on the line
    framing_ok: bool
    max_dev: float  # worst distance of a transition from start + k*bit (cycles)


def decode_line(line: list[int], bit: float, c0: int = 0) -> list[RxFrame]:
    """Decode 8N1 frames from a per-cycle line trace, as a spec receiver would:
    find the start edge, sample each bit in its middle, check the stop bit.
    Also measures how far every transition inside the frame is from its ideal
    position start + k * bit (frame timing)."""
    out: list[RxFrame] = []
    i = 1
    n = len(line)
    while i < n:
        if not (line[i - 1] == 1 and line[i] == 0):
            i += 1
            continue
        e = i
        if e + int(9.5 * bit) + 1 >= n:
            break
        bits = [line[e + int((k + 0.5) * bit)] for k in range(10)]
        data = sum(b << k for k, b in enumerate(bits[1:9]))
        dev = 0.0
        stop_end = e + int(round(10 * bit))
        for j in range(e + 1, min(stop_end, n)):
            if line[j] != line[j - 1]:
                k = round((j - e) / bit)
                dev = max(dev, abs((j - e) - k * bit))
        out.append(RxFrame(data, c0 + e, bits[0] == 0 and bits[9] == 1, dev))
        i = e + int(9.5 * bit)
        while i < n and line[i] == 0:  # a break: wait for the line to go idle
            i += 1
        i = max(i, 1)
    return out
