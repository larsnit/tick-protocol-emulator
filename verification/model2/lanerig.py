"""Shared rig for lane tests (ISS-07 conventions; see test_lane_timer_queue.py)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

import pytest

from tick.assembler import link_threads
from tick.isa import MissPolicy, PinMode, TickSource
from tick.iss2 import Chip, N_PINS

from conftest import make_cfg

HANG = "hang: JMP AL, hang\n"
PP = PinMode.PUSHPULL
OD = PinMode.OPENDRAIN
IN = PinMode.INPUT


def pins(*spec):
    """pins((phys, mode, idle[, filt]), ...) -> list of 4 logical-pin dicts."""
    out = []
    for s in spec:
        d = {"physical": s[0], "mode": s[1], "idle": s[2]}
        if len(s) > 3 and s[3]:
            d["glitch_filter"] = True
        out.append(d)
    return out


PP4 = pins((0, PP, 0), (1, PP, 0), (2, PP, 0), (3, PP, 0))


@dataclass
class Rec:
    cycle: int
    tick: list[bool]
    pad_out: list[int]  # after the step: pads during cycle+1
    pad_oe: list[int]
    level: list[int]  # resolved bus level given to this step
    miss: list[bool]
    running: list[bool]
    occupancy: list[int]
    credit: list[int]
    pending: list[bool]
    active: list[bool]
    inp: list[bool]
    complete: list[bool]
    evf: list[int]
    result_valid: list[bool]
    overrun: list[bool]
    arb: list[bool]
    result: list[int]
    cfg_err: list[bool]
    enable_r: list[bool]
    accepted: list[object]
    slot: Optional[int]
    pc: list[int]


@dataclass
class Rig:
    chip: Chip
    img: object
    ext: Callable[[int], list[int]] = lambda c: [1] * N_PINS
    recs: list[Rec] = field(default_factory=list)
    hooks: dict[int, Callable[["Rig"], None]] = field(default_factory=dict)

    def bus(self, cycle: int) -> list[int]:
        e = self.ext(cycle)
        out, oe = self.chip.pad_out, self.chip.pad_oe
        return [((out[p] if oe[p] else 1) & e[p]) & 1 for p in range(N_PINS)]

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            c = self.chip.cycle
            if c in self.hooks:
                self.hooks[c](self)
            lvl = self.bus(c)
            self.chip.step(lvl)
            tr = self.chip.trace[-1]
            ln = self.chip.lanes
            self.recs.append(
                Rec(
                    cycle=c,
                    tick=list(tr["tick"]),
                    pad_out=list(self.chip.pad_out),
                    pad_oe=list(self.chip.pad_oe),
                    level=lvl,
                    miss=[x.miss for x in ln],
                    running=[x.timer.running for x in ln],
                    occupancy=[x.occupancy for x in ln],
                    credit=[x.credit for x in ln],
                    pending=[x.pending is not None for x in ln],
                    active=[x.active is not None for x in ln],
                    inp=[x.inp is not None for x in ln],
                    complete=[x.complete for x in ln],
                    evf=[x.evf for x in ln],
                    result_valid=[x.result_valid for x in ln],
                    overrun=[x.overrun for x in ln],
                    arb=[x.arb for x in ln],
                    result=[x.result for x in ln],
                    cfg_err=[th.cfg_err for th in self.chip.core.threads],
                    enable_r=list(self.chip.core.enable_r),
                    accepted=list(tr["accepted"]),
                    slot=tr["slot"],
                    pc=list(tr["pc"]),
                )
            )

    def run_until(self, pred: Callable[[Rec], bool], limit: int = 400) -> Rec:
        for _ in range(limit):
            self.step()
            if pred(self.recs[-1]):
                return self.recs[-1]
        pytest.fail("condition not reached")

    def at(self, cycle: int) -> Rec:
        r = self.recs[cycle - self.recs[0].cycle]
        assert r.cycle == cycle
        return r

    def ticks(self, t: int = 0) -> list[int]:
        return [r.cycle for r in self.recs if r.tick[t]]

    def timed_accepts(self, t: int = 0) -> list[int]:
        out = []
        for r in self.recs:
            a = r.accepted[t]
            if a is not None and getattr(a, "timed", False):
                out.append(r.cycle)
        return out


def rig(t0_src: str, t0: dict, t1_src: str = HANG, t1: Optional[dict] = None,
        enable=(True, False), ext=None) -> Rig:
    img = link_threads([t0_src, t1_src])
    cfg = make_cfg(
        t0=t0, t1=t1, start0=img.symbols["t0_start"], start1=img.symbols["t1_start"]
    )
    chip = Chip(img, cfg)
    chip.enable = list(enable)
    chip.run = True
    r = Rig(chip, img)
    if ext is not None:
        r.ext = ext
    return r


def lane0(**kw) -> dict:
    d = {"pins": PP4, "per": 8.0, "phase": 0}
    d.update(kw)
    return d


