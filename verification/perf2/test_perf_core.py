"""Gate 5: PERF-07 (timed-op rate) and PERF-08 (wake and trap latency) at the
pads of the full RTL chip (padchip.PadChip, ISS in lockstep).

At the pads the bounds read (L_IN = 2, L_OUT = 1, req. §2):
* PERF-08 wake (CON-08): an input edge first at the pad in cycle M is visible
  in v = M + 2; the waiting thread's next X is by v + 2; an untimed SET there
  acts in its acceptance cycle X + 1 (CON-02) and reaches the pad at X + 2
  (CON-04): pad response by M + 6.
* PERF-08 trap (CON-09): the pins go idle with action cycle v + 1, at the pad
  in v + 2 = M + 4; the handler's first X is by v + 4, so an untimed SET in it
  reaches its pad by v + 6 = M + 8.
* PERF-07: a SET.T stream at PER = 3 toggles its pad on every tick, with no
  MISS, on both threads at once.
The input edge has a random phase against clk.
"""

from __future__ import annotations

import random

import pytest

from tick.assembler import link_threads
from verification.bus.harness import Bench, at_cycle

from conftest import make_cfg
from lanerig import HANG, IN, PP, pins
from padchip import PadChip

FALL, HIGH = 3, 1
NOEV = {"kind": HIGH, "pin": 3}


class EdgeAt:
    """Drives physical pin `pad` low from time `t` (cycles, random phase)."""

    def __init__(self, pad: int, t: float, phase: float) -> None:
        self.pad, self.c = pad, at_cycle(t, phase)

    def drive(self, c):
        return {self.pad: 0} if c >= self.c else {}

    def observe(self, c, level, chip_out, chip_oe):
        pass


def _first_low(b, pad, after):
    line = b.line(pad)
    return next(b.c0 + i for i in range(after - b.c0, len(line)) if line[i] == 0)


def _chip(srcs, cfgs, enable, seed):
    img = link_threads(list(srcs))
    cfg = make_cfg(t0=cfgs[0], t1=cfgs[1], start0=img.symbols["t0_start"],
                   start1=img.symbols["t1_start"])
    chip = PadChip(img, cfg, seed=seed)
    chip.enable, chip.run = list(enable), True
    return chip, img


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("t", [0, 1])
def test_PERF08_wake_at_pads(seed, t):
    """Both threads run; the waiting one answers an edge on pad 1 on its own
    output pad (0 or 4) within 6 cycles of the edge reaching pad 1."""
    rnd = random.Random(seed)
    waiter = "start: WAIT ev0\n SET lp0=0\n" + HANG
    busy = "loop: LDI r3, 0\n JMP AL, loop\n"
    pa = pins((0, PP, 1), (1, IN, 1), (2, IN, 1), (3, PP, 1))
    pb = pins((4, PP, 1), (1, IN, 1), (6, IN, 1), (7, PP, 1))
    ev = [{"kind": FALL, "pin": 1}, NOEV, NOEV, NOEV]
    cw = {"pins": pa if t == 0 else pb, "per": 8.0, "events": ev}
    cb = {"pins": pb if t == 0 else pa, "per": 8.0, "events": [NOEV] * 4}
    srcs = (waiter, busy) if t == 0 else (busy, waiter)
    cfgs = (cw, cb) if t == 0 else (cb, cw)
    chip, _ = _chip(srcs, cfgs, (True, True), seed)
    out_pad = 0 if t == 0 else 4
    b = Bench(chip, [EdgeAt(1, 60 + rnd.random() * 2, rnd.random())])
    b.step(100)
    M = _first_low(b, 1, b.c0)
    R = _first_low(b, out_pad, b.c0)
    assert R - M in (5, 6), (M, R)      # 5 or 6 by the waiter's slot parity


@pytest.mark.parametrize("seed", range(6))
def test_PERF08_trap_at_pads(seed):
    rnd = random.Random(seed)
    src = ("start: SET lp0=0\n loop: LDI r3, 0\n JMP AL, loop\n"
           "h: SET lp2=0\n hang2: JMP AL, hang2\n")
    img = link_threads([src, HANG])
    p = pins((0, PP, 1), (1, IN, 1), (2, PP, 1), (3, PP, 1))
    c0 = {"pins": p, "per": 8.0,
          "events": [{"kind": FALL, "pin": 1, "trap": True, "vector": img.symbols["t0.h"]},
                     NOEV, NOEV, NOEV]}
    chip, _ = _chip([src, HANG], [c0, None], (True, False), seed)
    b = Bench(chip, [EdgeAt(1, 60 + rnd.random() * 2, rnd.random())])
    b.step(100)
    M = _first_low(b, 1, b.c0)
    assert b.at(M)[0] == 0, "precondition: the program drove pad 0 low"
    idle = next(c for c in range(M, M + 10) if b.at(c)[0] == 1)
    assert idle == M + 4, ("pins idle with action cycle v + 1", M, idle)
    R = _first_low(b, 2, M)
    assert R <= M + 8, ("handler SET by v + 4, at the pad by M + 8", M, R)


@pytest.mark.parametrize("phase", [0, 1, 2])
def test_PERF07_set_t_stream_per3_both_threads(phase):
    """A sustained single-tick SET.T stream (2 SET.T + JMP per loop: one timed
    op every 3 cycles, the X slots every 2) on both threads at PER = 3: each
    tick changes the pad, both pads toggle every 3 cycles, no MISS."""
    src = "start: SET.T lp0=1\n SET.T lp0=0\n JMP AL, start\n"
    c0 = {"pins": pins((0, PP, 0), (1, IN, 1), (2, IN, 1), (3, IN, 1)), "per": 3.0,
          "phase": phase}
    c1 = {"pins": pins((4, PP, 0), (5, IN, 1), (6, IN, 1), (7, IN, 1)), "per": 3.0,
          "phase": phase}
    chip, _ = _chip([src, src], [c0, c1], (True, True), seed=phase)
    b = Bench(chip, [])
    b.step(400)
    for pad in (0, 4):
        line = b.line(pad)
        edges = [i for i in range(1, len(line)) if line[i] != line[i - 1]]
        assert len(edges) > 100, (pad, len(edges))
        gaps = [y - x for x, y in zip(edges, edges[1:])]
        assert set(gaps[1:]) == {3}, (pad, sorted(set(gaps)))
    assert not chip.lanes[0].miss and not chip.lanes[1].miss
