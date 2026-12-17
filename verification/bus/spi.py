"""SPI modes 0-3: a target model (for the chip as controller) and a controller
model (for the chip as target or monitor), with the checks VER-06 names.

Spec (Motorola SPI): CPOL = idle level of SCLK. The leading edge leaves the
idle level, the trailing edge returns to it. CPHA = 0: data is sampled on the
leading edge and changed on the trailing edge; the first bit is valid when CS
falls. CPHA = 1: data is changed on the leading edge and sampled on the
trailing edge. MSB first. MISO is only driven while CS is low.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .harness import at_cycle


@dataclass
class SpiTarget:
    """A target with clock-to-output t_co (cycles, >= 1) on MISO. It watches
    the resolved CS / SCLK / MOSI lines (driven by the chip)."""

    cs: int
    sclk: int
    mosi: int
    miso: int
    cpol: int
    cpha: int
    replies: list[int]
    t_co: float = 1.0
    phase: float = 0.0
    received: list[int] = field(default_factory=list)
    _prev: list[int] | None = None
    _out_bit: int = 1
    _pending: list[tuple[int, int]] = field(default_factory=list)  # (cycle, bit)
    _sh_out: int = 0xFF
    _bits_out: int = 0
    _sh_in: int = 0
    _bits_in: int = 0
    _selected: bool = False

    def drive(self, c: int) -> dict[int, int]:
        while self._pending and self._pending[0][0] <= c:
            self._out_bit = self._pending.pop(0)[1]
        return {self.miso: self._out_bit} if self._selected else {}

    def _next_out(self, c: int) -> None:
        bit = (self._sh_out >> 7) & 1
        self._sh_out = (self._sh_out << 1) & 0xFF
        self._bits_out += 1
        if self._bits_out == 8:
            self._bits_out = 0
            self._load()
        self._pending.append((at_cycle(c + self.t_co, self.phase), bit))

    def _load(self) -> None:
        self._sh_out = self.replies.pop(0) if self.replies else 0xFF

    def observe(self, c, level, out, oe) -> None:
        if self._prev is None:
            self._prev = list(level)
            return
        cs, sclk = level[self.cs], level[self.sclk]
        pcs, psclk = self._prev[self.cs], self._prev[self.sclk]
        if pcs == 1 and cs == 0:
            self._selected = True
            self._bits_out = self._bits_in = 0
            self._load()
            if self.cpha == 0:
                self._next_out(c)
        elif pcs == 0 and cs == 1:
            self._selected = False
        if self._selected and sclk != psclk:
            leading = psclk == self.cpol
            if leading == (self.cpha == 0):  # sample edge
                self._sh_in = ((self._sh_in << 1) | level[self.mosi]) & 0xFF
                self._bits_in += 1
                if self._bits_in == 8:
                    self.received.append(self._sh_in)
                    self._bits_in = 0
            else:  # shift edge
                self._next_out(c)
        self._prev = list(level)


@dataclass
class SpiController:
    """Drives CS, SCLK and MOSI push-pull with half period ``half`` (cycles) and
    samples MISO on its sample edges. ``frames``: list of transactions, each a
    list of bytes. Edge times are continuous; the chip sees them at c + phase."""

    cs: int
    sclk: int
    mosi: int
    miso: int
    cpol: int
    cpha: int
    half: float
    frames: list[list[int]]
    start: float = 20.0
    cs_setup: float | None = None  # CS fall to first edge (default: one period)
    gap: float = 40.0  # CS high time between transactions
    phase: float = 0.0
    mosi_setup: float | None = None  # MOSI changes this long before its sample edge
    read: list[list[int]] = field(default_factory=list)
    sample_times: list[float] = field(default_factory=list)
    _sched: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    _level: dict[int, int] = field(default_factory=dict)
    _samples: list[tuple[int, int, int]] = field(default_factory=list)  # (cycle, frame, bit idx)

    def __post_init__(self) -> None:
        sched: list[tuple[float, int, int]] = []
        t = self.start
        setup = self.cs_setup if self.cs_setup is not None else 2 * self.half
        idle = self.cpol
        sched.append((0.0, self.cs, 1))
        sched.append((0.0, self.sclk, idle))
        sched.append((0.0, self.mosi, 1))
        for fi, fr in enumerate(self.frames):
            bits = [(b >> (7 - i)) & 1 for b in fr for i in range(8)]
            sched.append((t, self.cs, 0))
            if self.cpha == 0:
                sched.append((t, self.mosi, bits[0]))
            e = t + setup
            for i, bit in enumerate(bits):
                lead, trail = e, e + self.half
                sched.append((lead, self.sclk, 1 - idle))
                sched.append((trail, self.sclk, idle))
                if self.cpha == 0:
                    self.sample_times.append(lead)
                    self._samples.append((at_cycle(lead, self.phase), fi, i))
                    if i + 1 < len(bits):
                        late = None if self.mosi_setup is None else lead + 2 * self.half - self.mosi_setup
                        sched.append((max(trail, late or trail), self.mosi, bits[i + 1]))
                else:
                    late = None if self.mosi_setup is None else trail - self.mosi_setup
                    sched.append((max(lead, late or lead), self.mosi, bit))
                    self.sample_times.append(trail)
                    self._samples.append((at_cycle(trail, self.phase), fi, i))
                e += 2 * self.half
            t_end = e - self.half + self.half  # CS hold: half a period after the last edge
            sched.append((t_end, self.cs, 1))
            self.read.append([0] * len(fr))
            t = t_end + self.gap
        self.end = t
        for ts, p, v in sorted(sched, key=lambda x: x[0]):
            self._sched.setdefault(at_cycle(ts, self.phase), []).append((p, v))

    def drive(self, c: int) -> dict[int, int]:
        for p, v in self._sched.get(c, []):
            self._level[p] = v
        return dict(self._level)

    def observe(self, c, level, out, oe) -> None:
        for sc, fi, i in self._samples:
            if sc == c:
                self.read[fi][i // 8] |= level[self.miso] << (7 - i % 8)

    def miso_unstable(self, bench) -> list[int]:
        """VER-06 'MISO stable through the sampling edge': the resolved MISO
        level is the same in the cycle before, of, and after each sample."""
        bad = []
        lv = bench.line(self.miso)
        for sc, _fi, _i in self._samples:
            k = sc - bench.c0
            if 1 <= k < len(lv) - 1 and not (lv[k - 1] == lv[k] == lv[k + 1]):
                bad.append(sc)
        return bad
