"""G1-5: random-program lockstep (VER-04). Random legal lane programs and
configurations on both threads, random external pin activity, the RTL lanes
in shadow lockstep with the ISS on every cycle. Three seeds; each must reach
the coverage goals below, so a generator that drifts into dull programs fails
instead of passing quietly.
"""

from __future__ import annotations

import random
from collections import Counter

import pytest

from tick.assembler import link_threads
from tick.cfg2 import Cfg2, EventCfg, ThreadCfg, enable_ok
from tick.isa import MissPolicy, PinMode, TickSource
from tick import iss2

from rtl2.shadow.shadow import Shadow

N_PROGS = 80
CYCLES = 600
# Lane log events every seed must hit (sw/tick/lane2.py log names), with a minimum count.
GOALS = {"miss": 20, "stretch": 3, "stretch_end": 3, "default": 3, "trap": 5, "cancel": 5,
         "wait_event": 20, "wait_tick": 10, "waitq": 5, "in_t": 20, "arb_trap": 1}

TC = ["", ", rearm", ", stop", ", idle"]


def rand_instr(rnd: random.Random) -> str:
    lp = rnd.randrange(4)
    ev = "|".join(f"ev{i}" for i in range(4) if rnd.random() < 0.4) or "ev0"
    r = rnd.randrange(4)
    pick = rnd.choices(
        ["set", "set_t", "xfer_out", "xfer_both", "xfer_in", "in", "in_t", "wait_ev",
         "wait_tick", "waitq", "evclr", "sig", "ldi"],
        weights=[4, 8, 8, 4, 5, 2, 5, 4, 4, 3, 1, 1, 3])[0]
    if pick == "set":
        return f"SET lp{lp}={rnd.randrange(2)}"
    if pick == "set_t":
        return f"SET.T lp{lp}={rnd.randrange(2)}"
    if pick == "xfer_out":
        return f"XFER r{r}, {rnd.randint(1, 8)}, out"
    if pick == "xfer_both":
        return f"XFER r{r}, {rnd.randint(1, 8)}, both"
    if pick == "xfer_in":
        return f"XFER {rnd.randint(1, 16)}, in"
    if pick == "in":
        return f"IN lp{lp}"
    if pick == "in_t":
        return f"IN.T lp{lp}"
    if pick == "wait_ev":
        return f"WAIT {ev}{rnd.choice(TC)}"
    if pick == "wait_tick":
        return f"WAIT {ev}|tick{rnd.choice(['', ', stop'])}" if rnd.random() < 0.5 else "WAIT tick"
    if pick == "waitq":
        return f"WAIT.Q {ev}{rnd.choice(TC)}"
    if pick == "evclr":
        return f"LDI r{r}, {rnd.randrange(16)}\n MTS EVCLR, r{r}"
    if pick == "sig":
        return f"MTS SIG, r{r}"
    return f"LDI r{r}, {rnd.randrange(256)}"


def rand_prog(rnd: random.Random, t: int) -> str:
    body = "\n ".join(rand_instr(rnd) for _ in range(rnd.randint(6, 20)))
    return (f"start: {body}\n JMP AL, start\n"
            f"h: LDI r3, {t}\n JMP AL, start\n")


def rand_cfg(rnd: random.Random, phys: list[int], vec: int) -> ThreadCfg:
    while True:
        th = ThreadCfg()
        th.pinmap = phys
        th.pinmode = [rnd.choice([int(PinMode.PUSHPULL), int(PinMode.OPENDRAIN),
                                  int(PinMode.OPENDRAIN), int(PinMode.INPUT)]) for _ in range(4)]
        th.pinidle = [rnd.randrange(2) for _ in range(4)]
        th.clk_en = rnd.random() < 0.5
        th.dout_lp, th.din_lp, th.clk_lp = rnd.sample(range(4), 3)
        th.msb_first = rnd.random() < 0.5
        th.cpol, th.cpha = rnd.random() < 0.5, rnd.random() < 0.5
        th.clk_follow = th.clk_en and rnd.random() < 0.3
        th.tick_source = int(TickSource.PIN_EDGE) if rnd.random() < 0.2 else int(TickSource.TIMER)
        th.tick_on_rise = rnd.random() < 0.5
        th.tick_pin = rnd.randrange(4)
        th.miss_policy = rnd.randrange(4)
        th.default_byte = rnd.randrange(256)
        th.per_fp = rnd.randint(16, 16 * 12)
        th.phase = rnd.randrange(4)
        th.miss_vec = vec
        th.events = []
        for _ in range(4):
            kind = rnd.randrange(9)
            th.events.append(EventCfg(kind=kind, pin=rnd.randrange(4), qual=rnd.randrange(4),
                                      trap=kind >= 2 and rnd.random() < 0.15, vector=vec,
                                      latched=rnd.random() < 0.5))
        th.glitch = rnd.randrange(16) if rnd.random() < 0.3 else 0
        th.ev_latch = sum(1 << i for i, e in enumerate(th.events) if e.latched)
        th.smp_dly = rnd.randrange(4) if rnd.random() < 0.3 else 0
        th.drv_dly = rnd.randrange(4) if rnd.random() < 0.3 else 0
        th.arb_trap = rnd.random() < 0.2
        th.arb_vec = vec
        if th.arb_trap:   # an ARB trap needs an open-drain DOUT (ENG-08); seed 2 had none
            th.pinmode[th.dout_lp] = int(PinMode.OPENDRAIN)
        # STRETCH with CLK_LP = DOUT is open question G1-Q5: not generated.
        if th.miss_policy == int(MissPolicy.STRETCH) and th.clk_lp == th.dout_lp:
            continue
        if th.miss_policy == int(MissPolicy.STRETCH):
            th.pinmode[th.clk_lp] = int(PinMode.OPENDRAIN)   # a stretch needs an open-drain CLK_LP
        if enable_ok(th):
            return th


def run_one(rnd: random.Random) -> tuple[Shadow, Counter]:
    srcs = [rand_prog(rnd, 0), rand_prog(rnd, 1)]
    img = link_threads(srcs)
    cfg = Cfg2()
    for t in range(2):
        cfg.threads[t] = rand_cfg(rnd, [4 * t + i for i in range(4)], img.symbols[f"t{t}.h"])
        cfg.threads[t].start_pc = img.symbols[f"t{t}_start"]
    chip = iss2.Chip(img, cfg)
    chip.enable = [True, True]
    chip.run = True
    sh = Shadow()
    ext = [1] * iss2.N_PINS
    off_at = rnd.randrange(CYCLES // 2, CYCLES) if rnd.random() < 0.3 else None
    for c in range(CYCLES):
        for p in range(iss2.N_PINS):
            if rnd.random() < 0.06:
                ext[p] ^= 1
        if off_at is not None and c == off_at:       # a disable: Q-10 cancel
            chip.enable = [False, True]
        if off_at is not None and c == off_at + 5:
            chip.enable = [True, True]
        chip.run = not (rnd.random() < 0.01)          # RUN = 0 now and then (PIN-06)
        out, oe = chip.pad_out, chip.pad_oe
        lvl = [((out[p] if oe[p] else 1) & ext[p]) & 1 for p in range(iss2.N_PINS)]
        sh.check(chip, lvl)
        if sh.mismatch is not None:
            break
        chip.step(lvl)
    seen = Counter(e for tr in chip.trace for lane in tr["lane_events"] for e in lane)
    return sh, seen


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_random_lockstep(seed):
    rnd = random.Random(seed)
    total, cycles = Counter(), 0
    for i in range(N_PROGS):
        sh, seen = run_one(rnd)
        assert sh.mismatch is None, f"seed {seed} program {i}: {sh.mismatch}"
        total += seen
        cycles += sh.compared
    short = {k: (total[k], n) for k, n in GOALS.items() if total[k] < n}
    print(f"seed {seed}: {cycles} cycles compared; coverage {dict(sorted(total.items()))}")
    assert not short, f"coverage goals missed (have, need): {short}"
