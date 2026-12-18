"""Gate 2: random-program lockstep of the cluster (core, IMEM, DMEM, lanes,
pin unit) against the ISS (VER-04, VER-05 at core level).

Random programs on both threads use the whole ISA: lane ops, ALU and ALU
immediate, LDM/STM, PULL/PUSH with random host FIFO traffic, MFS/MTS
(including PER/ECFG writes and SIG), conditional jumps, and a few raw random
words (reserved and illegal encodings, computed jumps, anything). Random pin
activity, enable toggles and RUN gaps. Every cycle is compared (shadow2).

Three seeds; each must reach the coverage goals of VER-05 that belong to the
core (the protocol-shaped stimulus of VER-05 is gate 3).
"""

from __future__ import annotations

import random
from collections import Counter

import pytest

from tick.assembler import link_threads
from tick.cfg2 import Cfg2
from tick import iss2

from rtl2.shadow.shadow2 import Shadow2
from rtl2.test_random_lockstep import rand_cfg, rand_instr

N_PROGS = 60
CYCLES = 700
GOALS = {
    "x_t0": 3000, "x_t1": 3000,
    "both_lanes_tick": 10,             # VER-05: both lanes tick in the same cycle
    "trap_while_other_posts": 1,       # VER-05: trap in one thread while the other posts
    "sig_before_wait": 3,              # VER-05: SIG before WAIT ...
    "sig_during_wait": 3,              # ... and during WAIT
    "dmem_back_to_back": 20,           # VER-05: back-to-back DMEM traffic from both threads
    "pin_conflict": 5,                 # VER-05: push-pull conflict (ERR.MAP)
    "enable_while_other_runs": 10,     # VER-05: enable while the other thread runs
    "credit_stall": 50, "pull_block": 20, "push_block": 5, "ill": 20,
    "store_then_load_other_thread": 10, "cfg_write": 20, "trap": 20,
}

ALU = ["mov", "add", "sub", "and", "or", "xor", "cmp", "shr"]
CONDS = ["AL", "Z", "NZ", "C", "NC", "R1--", "E0", "E1", "E2", "E3", "TK", "LAST", "CMD",
         "HE", "ERR", "ARB"]
MFS = ["RX", "RXH", "TIME_L", "TIME_H", "EVF", "ERR", "PER_L", "PER_M", "PER_H", "PHASE_L",
       "PHASE_H", "ECFG", "PC", "ID", "EVCLR", "SIG"]


KINDS = ["lane", "alu", "alui", "ldi", "ldm", "stm", "pull", "pull_nb", "push", "mfs", "mts_sig",
         "mts_cfg", "mts_err", "jmp"]
WEIGHTS = [10, 4, 3, 3, 3, 3, 2, 2, 2, 3, 1, 1, 1, 3]
# Program flavours: some programs are memory- or FIFO-heavy so that the
# VER-05 interaction goals are reached in every seed.
FLAVOURS = {
    "mixed": {},
    "memory": {"ldm": 12, "stm": 12, "lane": 2},
    "fifo": {"push": 10, "pull": 6, "lane": 3},
}


def core_instr(rnd: random.Random, labels: list[str], flavour: str = "mixed") -> str:
    r, s = rnd.randrange(4), rnd.randrange(4)
    w = [FLAVOURS[flavour].get(k, wt) for k, wt in zip(KINDS, WEIGHTS)]
    pick = rnd.choices(KINDS, weights=w)[0]
    if pick == "lane":
        return rand_instr(rnd)
    if pick == "alu":
        return f"ALU {rnd.choice(ALU)} r{r}, r{s}"
    if pick == "alui":
        return f"{rnd.choice(['ADDI', 'ANDI', 'XORI', 'CMPI'])} r{r}, {rnd.randrange(256)}"
    if pick == "ldi":
        return f"LDI r{r}, {rnd.randrange(256)}"
    if pick == "ldm":
        return f"LDM r{r}, [r{s}+{rnd.randrange(64)}]"
    if pick == "stm":
        return f"STM r{r}, [r{s}+{rnd.randrange(64)}]"
    if pick == "pull":
        return f"PULL r{r}"
    if pick == "pull_nb":
        return f"PULL.NB r{r}"
    if pick == "push":
        return f"PUSH r{r}, {rnd.choice(['data', 'eof', 'err'])}"
    if pick == "mfs":
        return f"MFS r{r}, {rnd.choice(MFS)}"
    if pick == "mts_sig":
        return f"MTS SIG, r{r}"
    if pick == "mts_cfg":
        spr = rnd.choice(["PER_L", "PER_M", "PHASE_L", "ECFG"])
        val = rnd.randrange(256) if spr != "ECFG" else rnd.choice([0, 1, 4, 5, 8, 9, 12, 13])
        return f"LDI r{r}, {val}\n MTS {spr}, r{r}"
    if pick == "mts_err":
        return f"LDI r{r}, {rnd.randrange(128)}\n MTS ERR, r{r}"
    return f"JMP {rnd.choice(CONDS)}, {rnd.choice(labels)}"


def rand_prog(rnd: random.Random, t: int, flavour: str = "mixed") -> str:
    n = rnd.randint(8, 22)
    labels = [f"l{i}" for i in range(n)]
    body = "\n".join(f"{labels[i]}: {core_instr(rnd, labels, flavour)}" for i in range(n))
    return f"start: {body}\n JMP AL, start\nh: LDI r3, {t}\n JMP AL, start\n"


def run_one(rnd: random.Random, cov: Counter) -> Shadow2:
    flavour = rnd.choice(list(FLAVOURS))
    img = link_threads([rand_prog(rnd, 0, flavour), rand_prog(rnd, 1, flavour)])
    pull_rate = rnd.choice([0.0, 0.05, 0.25])
    push_rate = rnd.choice([0.02, 0.1, 0.3])
    # A few raw random words: reserved/illegal encodings, computed jumps, anything.
    for _ in range(rnd.randrange(4)):
        a = rnd.randrange(len(img.words))
        img.words[a] = rnd.randrange(1 << 16) if rnd.random() < 0.5 else (
            (rnd.choice([13, 14, 15, 2, 6]) << 12) | rnd.randrange(1 << 12))
    cfg = Cfg2()
    for t in range(2):
        cfg.threads[t] = rand_cfg(rnd, [4 * t + i for i in range(4)], img.symbols[f"t{t}.h"])
        cfg.threads[t].start_pc = img.symbols[f"t{t}_start"]
        if rnd.random() < 0.3:  # share pins with the other thread: conflicts, OD sharing
            cfg.threads[t].pinmap = [rnd.randrange(8) for _ in range(4)]
    chip = iss2.Chip(img, cfg)
    for a in range(64):
        chip.dmem[a] = rnd.randrange(256)
    sh = Shadow2()
    en = [rnd.random() < 0.8, rnd.random() < 0.8]
    chip.enable = en
    chip.run = True
    ext = [1] * iss2.N_PINS
    last_dmem = None
    for c in range(CYCLES):
        for p in range(iss2.N_PINS):
            if rnd.random() < 0.06:
                ext[p] ^= 1
        if rnd.random() < 0.01:
            t = rnd.randrange(2)
            en[t] = not en[t]
            if en[t] and en[1 - t] and chip.core.enable_r[1 - t]:
                cov["enable_while_other_runs"] += 1
            chip.enable = list(en)
        chip.run = not (rnd.random() < 0.01)
        for t in range(2):
            if rnd.random() < push_rate:
                chip.host_push(t, rnd.randrange(256), rnd.random() < 0.2, rnd.random() < 0.1)
            if rnd.random() < pull_rate:
                chip.host_pull(t)
        out, oe = chip.pad_out, chip.pad_oe
        lvl = [((out[p] if oe[p] else 1) & ext[p]) & 1 for p in range(iss2.N_PINS)]
        sh.check(chip, lvl)
        if sh.mismatch is not None:
            break
        pre = [(th.waiting, th.wait_reason) for th in chip.core.threads]
        pre_pc = [th.pc for th in chip.core.threads]
        pre_credit = [ln.credit for ln in chip.lanes]
        traps = [chip.lanes[t].trap_req and chip.core.enable_r[t] and chip.run for t in range(2)]
        chip.step(lvl)
        core = chip.core
        x = core.x_thread
        if chip.lanes[0].tick and chip.lanes[1].tick:
            cov["both_lanes_tick"] += 1
        for t in range(2):
            if traps[t]:
                cov["trap"] += 1
                if core.issued[1 - t] is not None:
                    cov["trap_while_other_posts"] += 1
            if core.threads[t].map_err:
                cov["pin_conflict"] += 1
            if core.threads[t].ill:
                cov["ill"] += 1
        if core.sig_to[0] or core.sig_to[1]:
            w, why = pre[0 if core.sig_to[0] else 1]
            cov["sig_during_wait" if (w and why == "lane") else "sig_before_wait"] += 1
        if core.cfg_write is not None:
            cov["cfg_write"] += 1
        acc = None
        if x is not None:
            cov[f"x_t{x}"] += 1
            th = core.threads[x]
            word = chip._imem.words[pre_pc[x] & 127]
            op = word >> 12
            if th.waiting and not pre[x][0]:
                if th.wait_reason == "fifo_pull":
                    cov["pull_block"] += 1
                if th.wait_reason == "fifo_push":
                    cov["push_block"] += 1
            timed = (op in (0, 1) and (word >> 11) & 1) or (op == 2 and (word >> 4) & 0x21) or op == 6
            if timed and pre_credit[x] == 0 and th.pc == pre_pc[x] and not pre[x][0]:
                cov["credit_stall"] += 1
            if core.dmem_store is not None:
                acc = "st"
            elif op == 11 and not (word >> 11) & 1 and not pre[x][0]:
                acc = "ld"
        if acc is not None and last_dmem is not None and last_dmem[0] == 1 - x:
            cov["dmem_back_to_back"] += 1
            if acc == "ld" and last_dmem[1] == "st":
                cov["store_then_load_other_thread"] += 1
        last_dmem = (x, acc) if acc is not None else None
    sh.final(chip)
    return sh


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_random_lockstep_g2(seed):
    rnd = random.Random(1000 + seed)
    cov: Counter = Counter()
    cycles = 0
    for i in range(N_PROGS):
        sh = run_one(rnd, cov)
        assert sh.mismatch is None, f"seed {seed} program {i}: {sh.mismatch}"
        cycles += sh.compared
    short = {k: (cov[k], n) for k, n in GOALS.items() if cov[k] < n}
    print(f"seed {seed}: {cycles} cycles compared; coverage {dict(sorted(cov.items()))}")
    assert not short, f"coverage goals missed (have, need): {short}"
