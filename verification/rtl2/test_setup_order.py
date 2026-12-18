"""Gate 4: the host setup steps in every order, checked against the spec.

The RUN/ENABLE pin bug (gate 4, PIN-07) got through gates 0 to 3 because
every check compared the RTL with the ISS, which shared the misreading, and
every bring-up enabled threads together with RUN. This test runs the five
setup steps a host uses (CFG, IMEM load, ENABLE, RUN, SOFT_RESET) in all 120
orders on the full chip over SPI. The bench still runs the ISS in lockstep,
but the assertions here are written from the requirements, not from the ISS:

- PIN-06: no pad has OE while RUN = 0 (checked after every step);
- PIN-07: after the sequence, push-pull pins drive their idle level,
  open-drain idle 0 drives low, open-drain idle 1 and inputs are released;
- CORE-12: the program runs from START_PC (it drives LP3 low);
- CFG-02: a thread block written while the thread is enabled is ignored and
  sets ERR; the thread then keeps the CFG-04 reset configuration (all inputs);
- IMEM-02: an IMEM load while a thread is enabled is rejected and sets
  LINKERR.IMEM_REJECTED, so the program never runs;
- FIFO-04 / CTRL: SOFT_RESET clears FIFOs only; it changes no pin, and RUN
  keeps the value written with it;
- PIN-06 again: a RUN pause hides every pin and a resume shows the same pins.
"""

from __future__ import annotations

import itertools

import pytest

from tick.assembler import link_threads
from tick.cfg2 import ADDR_LINKERR, THREAD0_BASE, THREAD1_BASE, Cfg2, dict_to_thread_cfg
from tick.isa import PinMode

from rtl2.shadow.chip import ChipBench

STEPS = ("CFG", "IMEM", "ENABLE", "RUN", "SRST")
PROG_T0 = """
start: SET lp3=0
hang:  JMP AL, hang
"""
PROG_T1 = "hang: JMP AL, hang\n"
PP, OD, IN = PinMode.PUSHPULL, PinMode.OPENDRAIN, PinMode.INPUT
# (physical, mode, idle) per logical pin
PINS_T0 = [(0, PP, 1), (1, PP, 0), (2, OD, 0), (3, PP, 1)]
PINS_T1 = [(4, OD, 1), (5, PP, 1), (6, IN, 1), (7, IN, 0)]
LINKERR_IMEM_REJECTED = 1 << 2
ST_RUN, ST_ERR = 0x80, 0x08


def setup_image_cfg():
    img = link_threads([PROG_T0, PROG_T1])
    cfg = Cfg2()
    for t, pins in enumerate((PINS_T0, PINS_T1)):
        d = {"pins": [{"physical": p, "mode": m, "idle": i} for p, m, i in pins],
             "start_pc": img.symbols[f"t{t}_start"]}
        cfg.threads[t] = dict_to_thread_cfg(d)
    return img, cfg


def expected_pads(cfg_ok: bool, prog_ran: bool) -> tuple[list[int], list[int]]:
    """Pad OE and level the requirements give for the final state (RUN = 1,
    both threads enabled)."""
    oe, out = [0] * 8, [None] * 8
    if not cfg_ok:
        return oe, out                       # CFG-04: all pins input
    for pins in (PINS_T0, PINS_T1):
        for p, m, idle in pins:
            if m == PP:
                oe[p], out[p] = 1, idle      # PIN-07
            elif m == OD and idle == 0:
                oe[p], out[p] = 1, 0
    if prog_ran:
        out[3] = 0                           # CORE-12: SET lp3=0 from START_PC
    return oe, out


def pads(b: ChipBench) -> tuple[list[int], list[int]]:
    o = b.rtl.outputs()
    return ([(o["uio_oe"] >> i) & 1 for i in range(8)],
            [(o["uio_out"] >> i) & 1 for i in range(8)])


def check_pads(b: ChipBench, want_oe, want_out, what: str) -> None:
    oe, out = pads(b)
    assert oe == want_oe, f"{what}: OE {oe} != {want_oe}"
    for p in range(8):
        if want_out[p] is not None:
            assert out[p] == want_out[p], f"{what}: pad {p} = {out[p]}, want {want_out[p]}"


def run_order(order: tuple[str, ...]) -> None:
    img, cfg = setup_image_cfg()
    raw = cfg.to_bytes()
    b = ChipBench()
    run = 0
    enabled = False
    cfg_ok = imem_ok = False
    for step in order:
        if step == "CFG":
            b.cfg_write(THREAD0_BASE, list(raw[THREAD0_BASE:THREAD0_BASE + 0x1E]))
            b.cfg_write(THREAD1_BASE, list(raw[THREAD1_BASE:THREAD1_BASE + 0x1E]))
            cfg_ok = not enabled
        elif step == "IMEM":
            b.imem_write(0, list(img.words[:8]))
            imem_ok = not enabled
        elif step == "ENABLE":
            b.cfg_write(0x00, [0x03])
            enabled = True
        elif step == "RUN":
            b.cfg_write(0x01, [0x01])
            run = 1
        elif step == "SRST":
            b.cfg_write(0x01, [run | 0x02])  # SOFT_RESET, RUN unchanged
        b.idle(6)
        if not run:
            check_pads(b, [0] * 8, [None] * 8, f"{order} after {step} (RUN = 0, PIN-06)")
    b.idle(20)
    st = b.nop()
    assert st & ST_RUN, f"{order}: STATUS {st:#04x} without RUN"
    want_oe, want_out = expected_pads(cfg_ok, cfg_ok and imem_ok)
    check_pads(b, want_oe, want_out, f"{order} final")
    assert bool(st & ST_ERR) == (not cfg_ok), f"{order}: ERR {st:#04x} (CFG-02)"
    lerr = b.cfg_read(ADDR_LINKERR, 1)[0]
    assert bool(lerr & LINKERR_IMEM_REJECTED) == (not imem_ok), f"{order}: LINKERR {lerr:#x} (IMEM-02)"
    # PIN-06: a RUN pause hides every pin; a resume shows the same pins again
    b.cfg_write(0x01, [0x00])
    b.idle(6)
    check_pads(b, [0] * 8, [None] * 8, f"{order} paused")
    b.cfg_write(0x01, [0x01])
    b.idle(6)
    check_pads(b, want_oe, want_out, f"{order} resumed")


ORDERS = list(itertools.permutations(STEPS))


@pytest.mark.parametrize("part", range(4))
def test_setup_orders_against_spec(part):
    """All 120 orders, in four parts of 30 (pytest -n friendly)."""
    for order in ORDERS[part::4]:
        run_order(order)
