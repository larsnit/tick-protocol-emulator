"""G0-2: barrel core, pins, DMEM, FIFOs against iss2.Chip."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tick.assembler import link_threads
from tick.cfg2 import Cfg2, dict_to_thread_cfg
from tick.isa import HOST_FIFO_DEPTH, Op, PinMode, encode_ldi, encode_jmp, JmpCond
from tick.iss2 import Chip, N_PINS

from conftest import boot, make_cfg, ones

ROOT = Path(__file__).resolve().parents[2]


def test_CON01_slots():
    t0 = """
    start: SET lp0=1
           JMP AL, start
    """
    t1 = """
    start: SET lp0=1
           JMP AL, start
    """
    img = link_threads([t0, t1])
    cfg = make_cfg(start0=img.symbols["t0_start"], start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    boot(chip, enable=(True, True), settle=4)
    chip.trace.clear()
    for _ in range(16):
        chip.step(ones())
    for tr in chip.trace:
        cy = tr["cycle"]
        if tr["slot"] is None:
            continue
        if cy % 2 == 0:
            assert tr["slot"] == 0, tr
        else:
            assert tr["slot"] == 1, tr

    # Waiting thread leaves empty slots: T0 blocks on PULL, T1 runs.
    t0w = """
    start: PULL r0
           JMP AL, start
    """
    t1w = """
    start: SET lp0=1
           JMP AL, start
    """
    img2 = link_threads([t0w, t1w])
    cfg2 = make_cfg(start0=img2.symbols["t0_start"], start1=img2.symbols["t1_start"])
    chip2 = Chip(img2, cfg2)
    boot(chip2, enable=(True, True), settle=4)
    chip2.trace.clear()
    for _ in range(12):
        chip2.step(ones())
    even_slots = [tr["slot"] for tr in chip2.trace if tr["cycle"] % 2 == 0]
    odd_slots = [tr["slot"] for tr in chip2.trace if tr["cycle"] % 2 == 1]
    assert all(s is None for s in even_slots), even_slots
    assert all(s == 1 for s in odd_slots), odd_slots


def test_CON02_accept_next_cycle():
    """Untimed SET issued in X at n is accepted at n+1 (lane.accepting)."""
    src = """
    start: SET lp0=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=2)
    # Find the cycle where T0 executes SET (first X after boot).
    chip.trace.clear()
    for _ in range(6):
        chip.step(ones())
    set_cy = None
    for tr in chip.trace:
        if tr["slot"] == 0 and tr["pc"][0] == 1:
            # PC already advanced; SET was previous — look at accepting
            pass
    # Re-run with finer check: accepting appears one cycle after issue
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=2)
    chip.trace.clear()
    accept_cy = None
    issue_cy = None
    for i in range(8):
        chip.step(ones())
        tr = chip.trace[-1]
        if tr["accepted"][0] is not None and accept_cy is None:
            accept_cy = tr["cycle"]
        if tr["slot"] == 0 and issue_cy is None and tr["cycle"] >= 0:
            # first T0 execute issues SET
            issue_cy = tr["cycle"]
            break
    # Continue to see accept
    for _ in range(4):
        chip.step(ones())
        tr = chip.trace[-1]
        if tr["accepted"][0] is not None:
            accept_cy = tr["cycle"]
            break
    assert issue_cy is not None and accept_cy is not None
    assert accept_cy == issue_cy + 1


def test_CON04_LOUT():
    """Untimed SET in X at n → pad changes exactly at n+2 (accept n+1 + L_OUT)."""
    src = """
    start: SET lp0=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(
        t0={
            "pins": [
                {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1},
                {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
            ]
        },
        start0=0,
        start1=img.symbols["t1_start"],
    )
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=2)
    # After boot idle, pad0 may be idle=1 with OE from enable.
    chip.trace.clear()
    issue_cy = None
    for _ in range(10):
        before = chip.pad_out[0]
        chip.step(ones())
        tr = chip.trace[-1]
        if issue_cy is None and tr["slot"] == 0:
            issue_cy = tr["cycle"]
        if issue_cy is not None and chip.pad_out[0] == 0 and before != 0:
            assert tr["cycle"] == issue_cy + 2, (issue_cy, tr["cycle"])
            return
    pytest.fail("pad never fell")


def test_CON05_input_latency():
    # IN sets C := pin; wait until pad0 is low (C clear).
    src = """
    start: IN lp0
           JMP NC, seen
           JMP AL, start
    seen:  SET lp1=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])

    def run(filtered: bool):
        pins = [
            {"physical": 0, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": filtered},
            {"physical": 1, "mode": PinMode.PUSHPULL, "idle": 1},
            {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ]
        cfg = make_cfg(t0={"pins": pins}, start0=0, start1=img.symbols["t1_start"])
        chip = Chip(img, cfg)
        boot(chip, enable=(True, False), settle=4)
        # Drive pad0 low starting at cycle M (chip.cycle value during that step).
        pads = ones()
        # Let program poll a while at high
        for _ in range(4):
            chip.step(pads)
        M = chip.cycle
        pads[0] = 0
        seen_at = None
        for _ in range(20):
            chip.step(pads)
            if chip.pad_out[1] == 0 and chip.pad_oe[1]:
                seen_at = chip.trace[-1]["cycle"]
                break
        return M, seen_at

    M, seen = run(False)
    assert seen is not None
    # Visible at M+2; T0 samples on even slots; marker SET then pad at sample_slot+2
    # Looser bound: first marker no earlier than M+2
    assert seen >= M + 2

    M2, seen2 = run(True)
    assert seen2 is not None
    assert seen2 >= M2 + 3


def test_CON06_own_readback():
    src = """
    start: SET lp0=0
    wait:  IN lp0
           JMP NC, wait
           SET lp1=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    pins = [
        {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1},
        {"physical": 1, "mode": PinMode.PUSHPULL, "idle": 1},
        {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
        {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
    ]
    cfg = make_cfg(t0={"pins": pins}, start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=2)
    chip.trace.clear()
    issue = None
    marker = None
    for _ in range(40):
        chip.step(ones())
        tr = chip.trace[-1]
        if issue is None and tr["accepted"][0] is not None:
            issue = tr["cycle"]  # accept/action cycle
        if chip.pad_out[1] == 0 and chip.pad_oe[1] and marker is None:
            marker = tr["cycle"]
            break
    assert issue is not None and marker is not None
    # Own drive visible at a+L_OWN (=a+3); IN then JMP then SET → marker a few slots later
    assert marker >= issue + 3


def test_CORE02_no_branch_penalty():
    src = """
    start: JMP AL, tgt
           SET lp0=0
    tgt:   SET lp1=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(
        t0={
            "pins": [
                {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1},
                {"physical": 1, "mode": PinMode.PUSHPULL, "idle": 1},
                {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
            ]
        },
        start0=0,
        start1=img.symbols["t1_start"],
    )
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=2)
    chip.trace.clear()
    jmp_cy = None
    tgt_cy = None
    for _ in range(12):
        chip.step(ones())
        tr = chip.trace[-1]
        if tr["slot"] == 0:
            if jmp_cy is None:
                jmp_cy = tr["cycle"]
            elif tgt_cy is None and tr["pc"][0] >= 2:
                tgt_cy = tr["cycle"]
                break
    assert jmp_cy is not None and tgt_cy is not None
    # Next T0 slot is jmp_cy+2 (one slot, no penalty)
    assert tgt_cy == jmp_cy + 2


def test_CORE10_dmem_cross_thread():
    t0 = """
    start: LDI r0, 0
           LDI r1, 0xA5
           STM r1, [r0]
    hang:  JMP AL, hang
    """
    t1 = """
    start: LDI r0, 0
    loop:  LDM r1, [r0]
           CMPI r1, 0xA5
           JMP NZ, loop
           SET lp0=0
    hang:  JMP AL, hang
    """
    img = link_threads([t0, t1])
    cfg = make_cfg(
        t1={
            "pins": [
                {"physical": 4, "mode": PinMode.PUSHPULL, "idle": 1},
                {"physical": 5, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 6, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 7, "mode": PinMode.INPUT, "idle": 1},
            ]
        },
        start0=img.symbols["t0_start"],
        start1=img.symbols["t1_start"],
    )
    chip = Chip(img, cfg)
    boot(chip, enable=(True, True), settle=2)
    for _ in range(40):
        chip.step(ones())
        if chip.pad_out[4] == 0 and chip.pad_oe[4]:
            return
    pytest.fail("T1 never saw T0's store")


def test_CORE11_disabled_thread_inert():
    src = """
    start: SET lp0=0
           STM r0, [r0]
           PUSH r0, DATA
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    chip.enable = [False, False]
    chip.run = True
    for _ in range(10):
        chip.step(ones())
    assert chip.pad_oe == [0] * N_PINS
    assert chip._dmem.data[0] == 0
    assert len(chip.fifos.t2h[0].entries) == 0


def test_CORE13_reserved_opcode_sets_ill():
    # Hand-craft reserved opcode 0b1101_0000_0000_0000
    from tick.assembler import Image

    words = [0xD000, encode_jmp(JmpCond.AL, 1)]
    img = Image(words=words, symbols={"t0_start": 0})
    cfg = make_cfg(start0=0)
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=2)
    for _ in range(6):
        chip.step(ones())
    assert chip.core.threads[0].ill


def test_PIN05_conflicts():
    t0 = """
    start: SET lp0=1
    hang:  JMP AL, hang
    """
    t1 = """
    start: SET lp0=0
    hang:  JMP AL, hang
    """
    img = link_threads([t0, t1])
    # Both map LP0 → physical 0, push-pull
    cfg = make_cfg(
        t0={
            "pins": [
                {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1},
                {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
            ]
        },
        t1={
            "pins": [
                {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1},
                {"physical": 5, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 6, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 7, "mode": PinMode.INPUT, "idle": 1},
            ]
        },
        start0=0,
        start1=img.symbols["t1_start"],
    )
    chip = Chip(img, cfg)
    boot(chip, enable=(True, True), settle=2)
    for _ in range(20):
        chip.step(ones())
        if chip.core.threads[0].map_err or chip.core.threads[1].map_err:
            # Lowest (thread, lp) wins → T0 wins, T1 loses
            assert chip.core.threads[1].map_err
            return
    pytest.fail("ERR.MAP not set")


def test_FIFO02_push_pop_full():
    # Fill h2t[0], then same-cycle host push + core PULL keeps occupancy.
    src = """
    start: PULL r0
           JMP AL, start
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    for i in range(HOST_FIFO_DEPTH):
        assert chip.host_push(0, i)
        chip.host_flush()
    assert len(chip.fifos.h2t[0].entries) == HOST_FIFO_DEPTH
    boot(chip, enable=(True, False), settle=2)
    # Queue another push while full; core will PULL on even slot
    assert chip.host_push(0, 0xFE) is False
    before = len(chip.fifos.h2t[0].entries)
    # Step until a PULL executes
    for _ in range(8):
        chip.step(ones())
        if chip.core.threads[0].pc != 0 or len(chip.fifos.h2t[0].entries) != before:
            break
    after = len(chip.fifos.h2t[0].entries)
    assert after == before == HOST_FIFO_DEPTH


def test_ISS01_no_unlisted_exceptions():
    text = (ROOT / "sw" / "tick" / "iss2.py").read_text()
    found = re.findall(r"# EXCEPTION\s+(\S+):", text)
    allow: list[str] = []
    assert found == allow, f"unlisted EXCEPTION comments: {found}"
