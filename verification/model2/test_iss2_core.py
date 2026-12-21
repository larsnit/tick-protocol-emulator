"""G0-2 / G0-2-fix: barrel core, pins, DMEM, FIFOs against iss2.Chip."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tick.assembler import Image, link_threads
from tick.cfg2 import LINKERR_OVERFLOW
from tick.isa import HOST_FIFO_DEPTH, JmpCond, PinMode, encode_jmp, encode_wait
from tick.iss2 import Chip, N_PINS

from conftest import boot, make_cfg, ones, visible_in_cycle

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
    # Let T0 enter sleep
    for _ in range(4):
        chip2.step(ones())
    chip2.trace.clear()
    for _ in range(12):
        chip2.step(ones())
    even_slots = [tr["slot"] for tr in chip2.trace if tr["cycle"] % 2 == 0]
    odd_slots = [tr["slot"] for tr in chip2.trace if tr["cycle"] % 2 == 1]
    assert all(s is None for s in even_slots), even_slots
    assert all(s == 1 for s in odd_slots), odd_slots


def test_CON02_accept_next_cycle():
    src = """
    start: SET lp0=1
           SET lp0=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    chip.run = True
    chip.enable = [True, False]
    chip.step(ones())  # edge
    chip.trace.clear()
    issue_cy = None
    accept_cy = None
    for _ in range(10):
        chip.step(ones())
        tr = chip.trace[-1]
        # Second SET (lp0=0) is the one we care about for accept tracking
        if tr["slot"] == 0 and tr["pc"][0] == 2 and issue_cy is None:
            # just executed second SET; issue was this cycle
            issue_cy = tr["cycle"]
        if issue_cy is not None and tr["accepted"][0] is not None:
            if tr["accepted"][0].val == 0:
                accept_cy = tr["cycle"]
                break
    assert issue_cy is not None and accept_cy is not None
    assert accept_cy == issue_cy + 1


def test_CON04_LOUT():
    """ISS-07: SET issued at n, accepted at a=n+1; pad_out first changes after step(a)."""
    src = """
    start: SET lp0=1
           SET lp0=0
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
    chip.run = True
    chip.enable = [True, False]
    chip.step(ones())  # enable edge
    # First T0 X at cycle 2 issues SET 1; accept at 3; pad stays 1
    # Second SET 0 issued at 4; accept a=5; pad falls after step(5)
    chip.trace.clear()
    issue_fall = None
    for _ in range(12):
        before = chip.pad_out[0]
        chip.step(ones())
        tr = chip.trace[-1]
        if tr["slot"] == 0 and tr["pc"][0] == 2 and issue_fall is None:
            issue_fall = tr["cycle"]
        if issue_fall is not None:
            a = issue_fall + 1
            if tr["cycle"] == a - 1:
                assert chip.pad_out[0] == 1
            if tr["cycle"] == a:
                assert before == 1
                assert chip.pad_out[0] == 0
                return
    pytest.fail("pad_out did not fall after step(a)")


def test_CON05_input_latency():
    """Pad low from cycle M → visible exactly M+2 (unfiltered) / M+3 (filtered)."""

    def visible_series(filtered: bool, stim):
        """stim(cycle) -> pad0 level; returns dict cycle -> visible_in_cycle label."""
        src = "hang: JMP AL, hang\n"
        img = link_threads([src, src])
        pins = [
            {
                "physical": 0,
                "mode": PinMode.INPUT,
                "idle": 1,
                "glitch_filter": filtered,
            },
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ]
        cfg = make_cfg(t0={"pins": pins}, start0=0, start1=img.symbols["t1_start"])
        chip = Chip(img, cfg)
        boot(chip, enable=(True, False), settle=3)
        for _ in range(6):
            chip.step(ones())
        vis = {}
        for _ in range(20):
            cy, val = visible_in_cycle(chip, 0, 0)
            pads = ones()
            pads[0] = stim(cy) & 1
            chip.step(pads)
            vis[cy] = val
        return vis

    M = 10

    def low_from_M(cy):
        return 0 if cy >= M else 1

    vu = visible_series(False, low_from_M)
    assert vu[M + 1] == 1
    assert vu[M + 2] == 0

    vf = visible_series(True, low_from_M)
    assert vf[M + 2] == 1
    assert vf[M + 3] == 0

    def glitch(cy):
        return 0 if cy == M else 1

    vg = visible_series(True, glitch)
    for cy in range(M, M + 6):
        assert vg[cy] == 1, (cy, vg[cy])


def test_CON06_own_readback():
    """Own drive visible to IN in exactly a+3 (a+4 with filter)."""
    src = """
    start: SET lp0=1
           SET lp0=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])

    def run(filtered: bool):
        pins = [
            {
                "physical": 0,
                "mode": PinMode.PUSHPULL,
                "idle": 1,
                "glitch_filter": filtered,
            },
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ]
        cfg = make_cfg(t0={"pins": pins}, start0=0, start1=img.symbols["t1_start"])
        chip = Chip(img, cfg)
        chip.run = True
        chip.enable = [True, False]
        chip.step(ones())
        chip.trace.clear()
        a = None
        vis_at = {}
        for _ in range(20):
            cy, val = visible_in_cycle(chip, 0, 0)
            chip.step(ones())
            tr = chip.trace[-1]
            if (
                a is None
                and tr["accepted"][0] is not None
                and tr["accepted"][0].val == 0
            ):
                a = tr["cycle"]
            vis_at[cy] = val
        assert a is not None
        return a, vis_at

    a, vis = run(False)
    assert vis[a + 2] == 1
    assert vis[a + 3] == 0

    a2, vis2 = run(True)
    assert vis2[a2 + 3] == 1
    assert vis2[a2 + 4] == 0


def _in_line(n: int = 40) -> str:
    return "\n".join(["IN lp0"] * n) + "\nhang: JMP AL, hang\n"


def test_CON05_seen_by_IN():
    """External pad low from M: first IN with C=0 is in cycle M+2 (M+3 filtered)."""
    img = link_threads([_in_line(), _in_line()])

    def first_c_clear(filtered: bool) -> tuple[int, int]:
        pins = [
            {
                "physical": 0,
                "mode": PinMode.INPUT,
                "idle": 1,
                "glitch_filter": filtered,
            },
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ]
        cfg = make_cfg(
            t0={"pins": pins},
            t1={"pins": pins},
            start0=0,
            start1=img.symbols["t1_start"],
        )
        chip = Chip(img, cfg)
        boot(chip, enable=(True, True), settle=3)
        for _ in range(6):
            chip.step(ones())
        M = chip.cycle
        first = None
        for _ in range(16):
            cy = chip.cycle
            pads = ones()
            pads[0] = 0 if cy >= M else 1
            chip.step(pads)
            tr = chip.trace[-1]
            if tr["slot"] is None:
                continue
            t = tr["slot"]
            # IN sets C := pin; after X, C clear means saw low.
            if not chip.core.threads[t].c and first is None:
                first = tr["cycle"]
        assert first is not None
        return M, first

    M, first = first_c_clear(False)
    assert first == M + 2, (M, first)

    M, first = first_c_clear(True)
    assert first == M + 3, (M, first)


def test_CON06_seen_by_IN():
    """Own SET accepted in a: first IN with C=0 is in cycle a+3 (a+4 filtered)."""

    def first_after_own_set(filtered: bool) -> tuple[int, int]:
        # T0: SET then stream of IN; T1: IN stream (same phys pin).
        t0 = "SET lp0=0\n" + _in_line(40)
        t1 = _in_line(40)
        img = link_threads([t0, t1])
        pins0 = [
            {
                "physical": 0,
                "mode": PinMode.PUSHPULL,
                "idle": 1,
                "glitch_filter": filtered,
            },
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ]
        pins1 = [
            {
                "physical": 0,
                "mode": PinMode.INPUT,
                "idle": 1,
                "glitch_filter": filtered,
            },
            {"physical": 5, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 6, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 7, "mode": PinMode.INPUT, "idle": 1},
        ]
        cfg = make_cfg(
            t0={"pins": pins0},
            t1={"pins": pins1},
            start0=0,
            start1=img.symbols["t1_start"],
        )
        chip = Chip(img, cfg)
        chip.run = True
        chip.enable = [True, True]
        chip.step(ones())  # enable edge
        a = None
        first = None
        for _ in range(24):
            chip.step(ones())
            tr = chip.trace[-1]
            if a is None and tr["accepted"][0] is not None:
                a = tr["cycle"]
            if a is not None and tr["slot"] is not None and first is None:
                t = tr["slot"]
                # Skip the SET's own X; look for IN that saw low.
                if tr["cycle"] > a and not chip.core.threads[t].c:
                    first = tr["cycle"]
        assert a is not None and first is not None
        return a, first

    a, first = first_after_own_set(False)
    assert first == a + 3, (a, first)

    a, first = first_after_own_set(True)
    assert first == a + 4, (a, first)


def test_CORE02_no_branch_penalty():
    src = """
    start: JMP AL, tgt
           SET lp0=0
    tgt:   SET lp1=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=3)
    chip.trace.clear()
    jmp_cy = None
    tgt_cy = None
    for _ in range(12):
        chip.step(ones())
        tr = chip.trace[-1]
        if tr["slot"] == 0:
            if jmp_cy is None:
                jmp_cy = tr["cycle"]
            elif tgt_cy is None:
                tgt_cy = tr["cycle"]
                break
    assert jmp_cy is not None and tgt_cy is not None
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
    boot(chip, enable=(True, True), settle=3)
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


def test_CORE12_first_x_after_enable():
    """Registered ENABLE: first X is the first slot with enable_r already 1."""
    src = """
    start: SET lp0=1
    hang:  JMP AL, hang
    """
    img = link_threads([src, src])

    def first_x(enable_before_cycle: int, which: list[bool]):
        cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
        chip = Chip(img, cfg)
        chip.run = True
        # Steps before enable write
        for _ in range(enable_before_cycle):
            chip.step(ones())
        chip.enable = which
        chip.trace.clear()
        first = {0: None, 1: None}
        for _ in range(8):
            chip.step(ones())
            tr = chip.trace[-1]
            s = tr["slot"]
            if s is not None and first[s] is None:
                first[s] = tr["cycle"]
        return first

    # Enable both before cycle 0: edge in 0; T1 first X in 1; T0 first X in 2.
    f = first_x(0, [True, True])
    assert f[1] == 1, f
    assert f[0] == 2, f

    # Enable both before cycle 1: edge in 1; T0 first X in 2; T1 first X in 3.
    f = first_x(1, [True, True])
    assert f[0] == 2, f
    assert f[1] == 3, f

    # T0 only before 0 → first T0 X in 2; T1 never.
    f = first_x(0, [True, False])
    assert f[0] == 2, f
    assert f[1] is None, f

    # T1 only before 0 → first T1 X in 1.
    f = first_x(0, [False, True])
    assert f[1] == 1, f
    assert f[0] is None, f


def test_CORE13_reserved_opcode_sets_ill():
    words = [0xD000, encode_jmp(JmpCond.AL, 1)]
    img = Image(words=words, symbols={"t0_start": 0})
    cfg = make_cfg(start0=0)
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=3)
    for _ in range(6):
        chip.step(ones())
    assert chip.core.threads[0].ill


@pytest.mark.parametrize("word", [
    encode_wait(0, 0x11, q=True),      # WAIT.Q with TICK in the mask (ISA-03)
    encode_wait(1, 0x10),              # tick-WAIT with rearm
    encode_wait(3, 0x10),              # tick-WAIT with idle
    (6 << 12) | (3 << 4),              # XFER mode 3
    (6 << 12) | (8 << 6),              # XFER out with n = 9
])
def test_CORE13_G2Q1_illegal_encodings_run_as_reserved(word):
    """G2-Q1: an encoding of a defined opcode that the assembler never emits
    executes like a reserved opcode (NOP + sticky ERR.ILL) and sends nothing
    to the lane, so the core keeps the lane's input contract (lane_assume A5)."""
    img = Image(words=[word, encode_jmp(JmpCond.AL, 1)], symbols={"t0_start": 0})
    chip = Chip(img, make_cfg(start0=0))
    boot(chip, enable=(True, False), settle=3)
    seen = []
    for _ in range(6):
        chip.step(ones())
        seen.append(chip.core.issued[0])
    assert chip.core.threads[0].ill
    assert all(r is None for r in seen)
    assert not chip.core.threads[0].waiting


def test_CORE04_jmp_he():
    src = """
    start: JMP HE, empty
           SET lp1=0
    empty: SET lp0=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=3)
    for _ in range(10):
        chip.step(ones())
        if chip.pad_out[0] == 0 and chip.pad_oe[0]:
            assert chip.pad_out[1] == 1 or not chip.pad_oe[1]
            return
    pytest.fail("JMP HE did not take on empty FIFO")


def test_CORE07_pull_empty_sleeps_and_reexecutes():
    src = """
    start: PULL r0
           SET lp0=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=3)
    for _ in range(6):
        chip.step(ones())
    assert chip.core.threads[0].waiting
    assert chip.core.threads[0].pc == 0
    assert chip.pad_out[0] == 1  # SET not yet
    # Deliver a byte; next T0 slot should complete PULL then SET later
    assert chip.host_push(0, 0x11)
    chip.step(ones())  # odd: apply push
    for _ in range(6):
        chip.step(ones())
        if chip.core.threads[0].pc >= 1 and not chip.core.threads[0].waiting:
            assert chip.core.threads[0].regs[0] == 0x11
            return
    pytest.fail("PULL did not re-execute after data arrived")


def test_CORE07_push_full_sleeps():
    src = """
    start: PUSH r0, DATA
           SET lp0=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    for i in range(HOST_FIFO_DEPTH):
        # Fill t2h by running PUSH — instead poke entries
        chip.fifos.t2h[0].entries.append((0, i))
    chip.fifos.t2h[0].full_r = True
    chip.fifos.t2h[0].empty_r = False
    chip.fifos.t2h[0].count_r = HOST_FIFO_DEPTH
    boot(chip, enable=(True, False), settle=3)
    for _ in range(6):
        chip.step(ones())
    assert chip.core.threads[0].waiting
    assert chip.core.threads[0].wait_reason == "fifo_push"
    assert chip.pad_out[0] == 1


def test_CORE09_mfs_pc():
    src = """
    here:  MFS r0, PC
           CMPI r0, 0
           JMP NZ, bad
           SET lp0=0
    hang:  JMP AL, hang
    bad:   SET lp1=0
           JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=3)
    for _ in range(12):
        chip.step(ones())
        if chip.pad_out[0] == 0 and chip.pad_oe[0]:
            assert not (chip.pad_out[1] == 0 and chip.pad_oe[1])
            return
    pytest.fail("MFS PC mismatch")


def test_ISA01_mts_sig_sets_other_pending():
    """Replaced in G0-4: the SIG pending flag lives in the other thread's lane
    (EV-02 kind 8, always latched). T0 signals early; T1 waits on SIG much
    later and still completes, so the flag was set and held."""
    t0 = """
    start: LDI r0, 1
           MTS SIG, r0
    hang:  JMP AL, hang
    """
    t1 = "LDI r3, 0\n" * 10 + "WAIT ev0\nLDI r2, 5\nhang: JMP AL, hang\n"
    img = link_threads([t0, t1])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"],
                   t1={"events": [{"kind": 8}]})
    chip = Chip(img, cfg)
    boot(chip, enable=(True, True), settle=3)
    for _ in range(60):
        chip.step(ones())
    assert chip.core.threads[1].regs[2] == 5, "MTS SIG did not set the other thread's pending"


def test_PIN01_sync_reset_1_not_touched_by_run():
    img = link_threads(["hang: JMP AL, hang\n", "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    assert all(chip.pins.sync[p] == [1, 1] for p in range(N_PINS))
    chip.run = False
    chip.enable = [False, False]
    for _ in range(5):
        chip.step([0] * N_PINS)
    # Sync still advances while RUN=0 (PIN-01); first stage samples 0.
    assert chip.pins.sync[0][0] == 0
    # Reset value was 1; never forced back by RUN.
    chip.run = True
    chip.step([0] * N_PINS)
    assert chip.pins.sync[0][0] == 0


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
    boot(chip, enable=(True, True), settle=3)
    for _ in range(20):
        chip.step(ones())
        if chip.core.threads[1].map_err:
            assert not chip.core.threads[0].map_err
            return
    pytest.fail("ERR.MAP not set on loser")


def test_PIN05_opendrain_wired_and_no_error():
    t0 = """
    start: SET lp0=0
    hang:  JMP AL, hang
    """
    t1 = """
    start: SET lp0=1
    hang:  JMP AL, hang
    """
    img = link_threads([t0, t1])
    od = {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1}
    inp = {"physical": 1, "mode": PinMode.INPUT, "idle": 1}
    cfg = make_cfg(
        t0={"pins": [od, inp, inp, inp]},
        t1={"pins": [od, inp, inp, inp]},
        start0=0,
        start1=img.symbols["t1_start"],
    )
    chip = Chip(img, cfg)
    boot(chip, enable=(True, True), settle=3)
    for _ in range(16):
        chip.step(ones())
    assert not chip.core.threads[0].map_err
    assert not chip.core.threads[1].map_err
    # Wired-AND: T0 drives 0 → pad low with OE
    assert chip.pad_out[0] == 0 and chip.pad_oe[0] == 1


def test_PIN06_oe_off_when_disabled_or_not_run():
    src = """
    start: SET lp0=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=3)
    for _ in range(8):
        chip.step(ones())
    assert chip.pad_oe[0] == 1
    chip.enable = [False, False]
    chip.step(ones())  # edge down commits
    chip.step(ones())
    assert chip.pad_oe == [0] * N_PINS
    chip.enable = [True, False]
    chip.run = False
    for _ in range(4):
        chip.step(ones())
    assert chip.pad_oe == [0] * N_PINS


def test_PIN06_07_enable_before_run_keeps_idle_drive():
    """Found by the gate 4 pin-level test: a thread enabled while RUN = 0 must
    still show its idle drive once RUN = 1 (PIN-07), and a RUN pause hides the
    pins (PIN-06) without losing what they drove."""
    src = """
    start: SET lp1=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    pins = [{"physical": i, "mode": PinMode.PUSHPULL, "idle": 1} for i in range(4)]
    cfg = make_cfg(t0={"pins": pins}, start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    chip.run = False
    chip.enable = [True, False]
    for _ in range(4):
        chip.step(ones())
    assert chip.pad_oe == [0] * N_PINS                 # PIN-06 while RUN = 0
    chip.run = True
    for _ in range(8):
        chip.step(ones())
    assert chip.pad_oe[:4] == [1, 1, 1, 1]            # PIN-07 idle drive survived
    assert chip.pad_out[:4] == [1, 0, 1, 1]           # and the program ran (SET lp1=0)
    chip.run = False
    chip.step(ones())
    assert chip.pad_oe == [0] * N_PINS                 # PIN-06
    chip.run = True
    chip.step(ones())
    assert chip.pad_oe[:4] == [1, 1, 1, 1] and chip.pad_out[:4] == [1, 0, 1, 1]


def test_PIN07_idle_drive_after_enable():
    img = link_threads(["hang: JMP AL, hang\n", "hang: JMP AL, hang\n"])

    def check(mode, idle, expect_oe, expect_out=None):
        pins = [
            {"physical": 0, "mode": mode, "idle": idle},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ]
        cfg = make_cfg(t0={"pins": pins}, start0=0, start1=img.symbols["t1_start"])
        chip = Chip(img, cfg)
        chip.run = True
        chip.enable = [True, False]
        chip.step(ones())  # edge cycle → idle commits
        assert chip.pad_oe[0] == expect_oe
        if expect_out is not None:
            assert chip.pad_out[0] == expect_out

    check(PinMode.PUSHPULL, 1, 1, 1)
    check(PinMode.PUSHPULL, 0, 1, 0)
    check(PinMode.OPENDRAIN, 1, 0)  # release
    check(PinMode.OPENDRAIN, 0, 1, 0)  # drive low


def test_FIFO01_depth_8_all_usable():
    img = link_threads(["hang: JMP AL, hang\n", "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    for t in (0, 1):
        for i in range(HOST_FIFO_DEPTH):
            assert chip.host_push(t, i) is True
            chip.step(ones())
        assert chip.host_push(t, 0xFF) is False
        chip.step(ones())
        assert chip.linkerr & LINKERR_OVERFLOW
        chip.linkerr = 0
        assert len(chip.fifos.h2t[t].entries) == HOST_FIFO_DEPTH
        # t2h fill via direct push from "core" path: use host_pull empty + manual
        for i in range(HOST_FIFO_DEPTH):
            chip.fifos.t2h[t].entries.append((0, i))
        chip.fifos.t2h[t].full_r = True
        chip.fifos.t2h[t].count_r = HOST_FIFO_DEPTH
        chip.fifos.t2h[t].empty_r = False
        assert len(chip.fifos.t2h[t].entries) == HOST_FIFO_DEPTH


def test_FIFO02_push_pop_full():
    src = """
    start: PULL r0
           JMP AL, start
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    # Fill while stopped so T0 cannot drain.
    for i in range(HOST_FIFO_DEPTH):
        assert chip.host_push(0, i)
        chip.step(ones())
    assert len(chip.fifos.h2t[0].entries) == HOST_FIFO_DEPTH
    chip.run = True
    chip.enable = [True, False]
    chip.step(ones())  # enable edge (cycle 0), no X
    # Same cycle as first T0 X (cycle 2): host push while full + core PULL.
    chip.step(ones())  # cycle 1 (T1 empty)
    assert chip.host_push(0, 0xFE) is False
    chip.step(ones())  # cycle 2: T0 PULL + host push
    tr = chip.trace[-1]
    assert tr["slot"] == 0
    assert len(chip.fifos.h2t[0].entries) == HOST_FIFO_DEPTH
    assert chip.fifos.h2t[0].entries[-1][0] == 0xFE


def test_FIFO04_soft_reset_clears():
    img = link_threads(["hang: JMP AL, hang\n", "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    for t in (0, 1):
        chip.host_push(t, 1)
        chip.step(ones())
        chip.fifos.t2h[t].entries.append((0, 2))
    chip.soft_reset()
    for t in (0, 1):
        assert len(chip.fifos.h2t[t].entries) == 0
        assert len(chip.fifos.t2h[t].entries) == 0
        assert chip.fifos.h2t[t].empty_r and chip.fifos.t2h[t].empty_r



def test_FIFO04_soft_reset_keeps_thread_and_CORE12_clears_sticky():
    """0.2.9 (G4-Q1, G4-Q3): SOFT_RESET leaves the thread alone (PC, sticky
    errors); a disable/enable edge restarts it and clears its sticky bits."""
    img = Image(words=[0xD000, encode_jmp(JmpCond.AL, 1)], symbols={"t0_start": 0})
    chip = Chip(img, make_cfg(start0=0))
    boot(chip, enable=(True, False), settle=3)
    for _ in range(6):
        chip.step(ones())
    assert chip.core.threads[0].ill and chip.core.threads[0].pc == 1
    chip.soft_reset()
    for _ in range(2):
        chip.step(ones())
    assert chip.core.threads[0].ill                      # FIFO-04: nothing else
    assert chip.core.threads[0].pc == 1 and chip.enable[0]
    chip.enable = [False, False]
    chip.step(ones())
    chip.enable = [True, False]
    chip.step(ones())
    assert not chip.core.threads[0].ill                  # CORE-12 (0.2.9)
    assert chip.core.threads[0].pc == 0

def test_CON07_fifo_status_visible_next_slot():
    src = """
    start: PULL r0
           SET lp0=0
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=3)
    for _ in range(4):
        chip.step(ones())
    assert chip.core.threads[0].waiting
    assert chip.host_push(0, 0x55)
    # Push commits this step (odd); T0 next slot is even — status visible then.
    chip.step(ones())
    assert not chip.fifos.h2t[0].empty_r
    chip.step(ones())  # T0 wakes and PULLs
    assert not chip.core.threads[0].waiting
    assert chip.core.threads[0].regs[0] == 0x55


def test_DMEM01_address_wraps():
    # Assembler rejects off>63; exercise wrap via rb+off with rb=64-encoded as 0x40.
    src = """
    start: LDI r0, 64
           LDI r1, 0x3C
           STM r1, [r0]
           LDI r0, 0
           LDM r2, [r0]
           CMPI r2, 0x3C
           JMP NZ, bad
           SET lp0=0
    hang:  JMP AL, hang
    bad:   SET lp1=0
           JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    cfg = make_cfg(start0=0, start1=img.symbols["t1_start"])
    chip = Chip(img, cfg)
    boot(chip, enable=(True, False), settle=3)
    for _ in range(40):
        chip.step(ones())
        if chip.pad_out[0] == 0 and chip.pad_oe[0]:
            return
    pytest.fail("DMEM wrap failed")


def test_ISS01_no_unlisted_exceptions():
    # ISS-01: every same-cycle dependency is a reviewed exception, one allow-list
    # entry (with its requirement ID) per `# EXCEPTION <ID>:` comment.
    found = []
    for name in ("iss2.py", "lane2.py"):
        text = (ROOT / "sw" / "tick" / name).read_text()
        found += re.findall(r"# EXCEPTION\s+(\S+):", text)
    allow = [
        "FIFO-02",  # iss2: core FIFO strobes act in the same cycle as X
        "CON-10",  # lane2 Events: re-arm acts in the cycle the event is visible
        "ENG-05",  # lane2 Queue->Engine: CPHA=0 first bit when the job becomes active
        "Q-09",  # lane2 Events->Queue: event visible with the tick adds its EVF bit
        "Q-05",  # lane2 Queue: next entry accepted in the completing cycle is active
        "Q-08",  # lane2 Queue: CPHA=0 dry point decided after accept in the same cycle
        "Q-17",  # lane2 Lane: stretch ends in the cycle a new entry becomes active
        "TMR-06",  # lane2 Lane: pin edge visible in v is a tick in v
        "Q-14",  # lane2 Queue: WAIT.Q completion activates the next entry in v
    ]
    assert sorted(found) == sorted(allow), f"EXCEPTION comments {found} != allow-list {allow}"


def test_host_push_one_per_cycle():
    img = link_threads(["hang: JMP AL, hang\n", "hang: JMP AL, hang\n"])
    chip = Chip(img, make_cfg())
    assert chip.host_push(0, 1)
    with pytest.raises(RuntimeError, match="second host_push"):
        chip.host_push(0, 2)
