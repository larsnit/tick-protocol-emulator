"""Gate 5: the ISS host-link model (tick.host2_model) against the full-chip RTL,
byte for byte.

The same random sequence of host-library operations runs on both targets; every
byte the chip returned (STATUS, read data, PULL pairs) must be identical. With
the chip stopped this covers every command, auto-increment, the access rules
(IMEM/DMEM rejected while enabled, CFG-02), W1C, BADCMD, FIFO overflow and
soft reset; with the echo program running it covers the FIFOs in use.
"""

from __future__ import annotations

import random

import pytest

from tick import host2 as H
from tick.assembler import link_threads
from tick.cfg2 import Cfg2, dict_to_thread_cfg
from tick.isa import PinMode

from hostlib.benches import model_target, rtl_target

GAP = 120          # cycles between transactions on both targets

ECHO = "start: PULL r0\n       PUSH r0, DATA\n       JMP AL, start\n"


def _echo_program():
    img = link_threads([ECHO, ECHO.replace("DATA", "EVT")])
    cfg = Cfg2()
    base = {"pins": [{"physical": i, "mode": PinMode.INPUT, "idle": 1} for i in range(4)]}
    cfg.threads[0] = dict_to_thread_cfg({**base, "start_pc": 0})
    cfg.threads[1] = dict_to_thread_cfg({**base, "start_pc": img.symbols["t1_start"]})
    return img.words, bytes(cfg.to_bytes())


def _ops(seed: int, n: int, running: bool):
    rnd = random.Random(seed)
    out = []
    for _ in range(n):
        k = rnd.randrange(12)
        if k == 0:
            out.append(("nop",))
        elif k == 1:
            a = rnd.choice([0x10, 0x30]) + rnd.randrange(0x1E)
            out.append(("cfg_write", a, [rnd.randrange(256) for _ in range(rnd.randint(1, 4))]))
        elif k == 2:
            a = rnd.randrange(0x50)
            out.append(("cfg_read", a, rnd.randint(1, min(12, 0x60 - a))))
        elif k == 3:
            a = rnd.randrange(120)
            out.append(("imem_write", a, [rnd.randrange(1 << 16) for _ in range(rnd.randint(1, 8))]))
        elif k == 4:
            out.append(("imem_read", rnd.randrange(120), rnd.randint(1, 8)))
        elif k == 5:
            out.append(("dmem_write", rnd.randrange(56), [rnd.randrange(256) for _ in range(rnd.randint(1, 8))]))
        elif k == 6:
            out.append(("dmem_read", rnd.randrange(56), rnd.randint(1, 8)))
        elif k == 7:
            out.append(("push", rnd.randrange(2), [rnd.randrange(256) for _ in range(rnd.randint(1, 6))],
                        rnd.random() < .3, rnd.random() < .3))
        elif k == 8:
            out.append(("pull", rnd.randrange(2), rnd.randint(1, 6)))
        elif k == 9:
            out.append(("raw", [rnd.choice([0x07, 0x08, 0x18, 0x22, 0x40, 0xFF]), rnd.randrange(256)]))
        elif k == 10:
            out.append(("cfg_write", H.REG_LINKERR, [rnd.randrange(16)]))
        else:
            v = rnd.choice([H.CTRL_SOFT_RESET, H.CTRL_IRQ_EN_RX | H.CTRL_IRQ_EN_ERR, 0x30, 0])
            out.append(("cfg_write", H.REG_CTRL, [v | (H.CTRL_RUN if running else 0)]))
    return out


def _run(tgt, ops, running: bool):
    h = H.TickHost(tgt)
    log = []
    if running:
        words, cfg = _echo_program()
        h.load(words, cfg)
        tgt.idle(GAP)
    for op in ops:
        name, args = op[0], op[1:]
        if name == "raw":
            res = h.transact(bytes(args[0]))
        elif name == "push":
            res = h.push(args[0], args[1], cmd=args[2], last=args[3])
        else:
            res = getattr(h, name)(*args)
        log.append((op, h.last_status, res if not isinstance(res, bytes) else list(res)))
        tgt.idle(GAP)
    return log


@pytest.mark.parametrize("seed,running", [(1, False), (2, False), (3, True), (4, True)])
def test_model_matches_rtl(seed, running):
    ops = _ops(seed, 60, running)
    rtl = _run(rtl_target(), ops, running)
    model = _run(model_target(), ops, running)
    for i, (a, b) in enumerate(zip(rtl, model)):
        assert a == b, f"op {i}: RTL {a} vs model {b}"
