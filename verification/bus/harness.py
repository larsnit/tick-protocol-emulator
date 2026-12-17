"""Per-cycle bus resolution between the chip and external device models.

Contract (ISS-07): before ``chip.step()`` for cycle c, ``chip.pad_out`` and
``chip.pad_oe`` are what the chip drives during c. Each device says what it
drives during c; the bench resolves every physical pin and passes the levels
to ``chip.step()`` as ``pad_in``.

Resolution of one pin, in order:
  * any driver pulling 0 (chip or device) -> 0;
  * otherwise any push-pull driver at 1 -> 1;
  * otherwise released: the pull-up raises the line ``rise[p]`` cycles after
    the last release (0 = at once). A line that was never pulled is high.
A push-pull 1 against a 0 from another driver is recorded in ``conflicts``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional, Protocol

N_PINS = 8


def at_cycle(t: float, phase: float) -> int:
    """First cycle whose sampling instant (c + phase) is at or after time t."""
    return math.ceil(t - phase - 1e-9)


class Device(Protocol):
    def drive(self, c: int) -> dict[int, int]:
        """Pins this device drives during cycle c: {pin: 0 | 1}. A device on an
        open-drain wire only ever returns 0 (release = leave the pin out)."""

    def observe(self, c: int, level: list[int], chip_out: list[int], chip_oe: list[int]) -> None:
        """Called after cycle c with the resolved levels and the chip's pads."""


@dataclass
class Host:
    """Host side of the FIFOs through the host-link API only."""

    chip: object
    t: int
    tx: list[tuple[int, bool]] = field(default_factory=list)  # (byte, last) to push
    rx: list[tuple[int, int, int]] = field(default_factory=list)  # (cycle, tag, data)
    push_from: int = 0  # first cycle a push may happen

    def send(self, data: bytes | list[int], last_on_final: bool = False) -> None:
        data = list(data)
        for i, b in enumerate(data):
            self.tx.append((b & 0xFF, last_on_final and i == len(data) - 1))

    def service(self) -> None:
        c = self.chip.cycle
        if self.tx and c >= self.push_from:
            fifo = self.chip.fifos.h2t[self.t]
            if len(fifo.entries) < 8:
                b, last = self.tx.pop(0)
                self.chip.host_push(self.t, b, last=last)
        head = self.chip.host_pull(self.t)
        if head is not None:
            self.rx.append((c, head[0], head[1]))


@dataclass
class Bench:
    chip: object
    devices: list = field(default_factory=list)
    hosts: list[Host] = field(default_factory=list)
    rise: dict[int, int] = field(default_factory=dict)  # pin -> rise time in cycles
    level: list[list[int]] = field(default_factory=list)  # per cycle, resolved
    chip_out: list[list[int]] = field(default_factory=list)
    chip_oe: list[list[int]] = field(default_factory=list)
    conflicts: list[tuple[int, int]] = field(default_factory=list)
    _released_at: list[Optional[int]] = field(default_factory=lambda: [None] * N_PINS)
    _low: list[bool] = field(default_factory=lambda: [False] * N_PINS)
    c0: int = 0

    def __post_init__(self) -> None:
        self.c0 = self.chip.cycle

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            self._step()

    def run_until(self, pred, limit: int) -> int:
        for _ in range(limit):
            self._step()
            if pred():
                return self.chip.cycle - 1
        raise AssertionError("condition not reached")

    def _step(self) -> None:
        chip = self.chip
        c = chip.cycle
        out, oe = list(chip.pad_out), list(chip.pad_oe)
        drv = [d.drive(c) for d in self.devices]
        lvl = [1] * N_PINS
        for p in range(N_PINS):
            vals = [x[p] for x in drv if p in x]
            if oe[p]:
                vals.append(out[p])
            if 0 in vals:
                if 1 in vals:
                    self.conflicts.append((c, p))
                lvl[p] = 0
                self._low[p] = True
                self._released_at[p] = None
            elif 1 in vals:
                lvl[p] = 1
                self._low[p] = False
            else:
                if self._low[p]:
                    if self._released_at[p] is None:
                        self._released_at[p] = c
                    if c - self._released_at[p] >= self.rise.get(p, 0):
                        self._low[p] = False
                lvl[p] = 0 if self._low[p] else 1
        for h in self.hosts:
            h.service()
        chip.step(lvl)
        self.level.append(lvl)
        self.chip_out.append(out)
        self.chip_oe.append(oe)
        for d in self.devices:
            d.observe(c, lvl, out, oe)

    # -- views -------------------------------------------------------------

    def line(self, p: int) -> list[int]:
        return [x[p] for x in self.level]

    def at(self, c: int) -> list[int]:
        return self.level[c - self.c0]

    def chip_pulls(self, c: int, p: int) -> bool:
        i = c - self.c0
        return bool(self.chip_oe[i][p] and self.chip_out[i][p] == 0)
