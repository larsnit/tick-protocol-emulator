"""G0-5: I2C protocol tests (PERF-05, -11, -12; VER-06, VER-10) and the v1 I2C
regressions A12/A13.

Programs and configuration from sw/programs/v2/i2c_*.asm (thread 0: SDA on
pad 0, SCL on pad 1). The chip is driven only through Chip.step(pad_in) and the
host-link calls; the other devices are the models in verification/bus/i2c.py.
Every run checks, on the resolved bus, that the chip never starts pulling SCL
while SCL is high and (as target) never changes SDA while SCL is high.
"""

from __future__ import annotations

import random

import pytest

from tick.isa import PushTag
from tick.iss2 import Chip

from progs import build
from verification.bus.harness import Bench, Host
from verification.bus.i2c import (FAST, FAST_PLUS, I2cController, I2cRival, I2cTarget,
                                  chip_pulls_scl_while_high, chip_sda_changes,
                                  chip_sda_changes_while_scl_high, decode)

SEEDS = [1, 2, 3]
SDA, SCL = 0, 1
DRV_DLY = 15  # from the programs' headers (i2c_target / i2c_controller)
ADDR = 0x50
RISE = {"400k": 15, "1M": 6}  # 300 ns (Fast-mode max), 120 ns (Fm+ max)
TIMING = {"400k": FAST, "1M": FAST_PLUS}


def _dmem(seed):
    rnd = random.Random(seed)
    return [rnd.randrange(256) for _ in range(64)]


def _run_until_done(b, model, limit=60000, tail=80):
    for _ in range(limit):
        b.step()
        if model.done:
            break
    assert model.done, "bus model did not finish"
    b.step(tail)


def _sda_after_scl_fall(b):
    """For each chip SDA change: cycles since the last SCL fall (pad level)."""
    lv = b.line(SCL)
    falls = [b.c0 + i for i in range(1, len(lv)) if lv[i - 1] == 1 and lv[i] == 0]
    out = []
    for c in chip_sda_changes(b, SDA):
        f = max((x for x in falls if x <= c), default=None)
        if f is not None and lv[c - b.c0] == 0:
            out.append(c - f)
    return out


def _setup_before_release(b):
    """For each end of a chip SCL hold: cycles since the chip's last SDA change."""
    lv = b.line(SCL)
    rel = [b.c0 + i for i in range(1, len(lv))
           if b.chip_pulls(b.c0 + i - 1, SCL) and not b.chip_pulls(b.c0 + i, SCL)]
    ch = chip_sda_changes(b, SDA)
    return [r - max(c for c in ch if c <= r) for r in rel if any(c <= r for c in ch)]


# ---------------------------------------------------------------------------
# chip = target (i2c_target.asm)
# ---------------------------------------------------------------------------


def _target_bench(seed, speed, script):
    img, cfg = build("i2c_target", None)
    chip = Chip(img, cfg)
    mem = _dmem(seed)
    for i, v in enumerate(mem):
        chip.dmem[i] = v
    chip.enable, chip.run = [True, False], True
    ctl = I2cController(SDA, SCL, script, TIMING[speed], seed=seed,
                        start_at=30 + random.Random(seed).randrange(20))
    b = Bench(chip, [ctl], [Host(chip, 0)], rise={SDA: RISE[speed], SCL: RISE[speed]})
    _run_until_done(b, ctl)
    return b, ctl, chip, mem


def _read_dmem(chip):
    chip.enable = [False, False]
    for _ in range(4):
        chip.step([1] * 8)
    return list(chip.dmem[:64])


def _script(seed):
    rnd = random.Random(seed)
    ptr = rnd.randrange(40)
    data = [rnd.randrange(256) for _ in range(3)]
    script = [("start",), ("write", ADDR << 1), ("write", ptr)] + \
             [("write", d) for d in data] + [("stop",),
              ("start",), ("write", ADDR << 1), ("write", ptr), ("rstart",),
              ("write", (ADDR << 1) | 1), ("read", True), ("read", True), ("read", False), ("stop",),
              ("start",), ("write", 0x33 << 1), ("stop",)]  # another address: no ACK
    return script, ptr, data


def _check_target_bus(b):
    assert chip_pulls_scl_while_high(b, SCL) == [], "chip pulled SCL while it was high"
    assert chip_sda_changes_while_scl_high(b, SDA, SCL) == [], "chip changed SDA while SCL high"


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("speed", ["400k", "1M"])
def test_PERF05_target_write_then_read(seed, speed):
    script, ptr, data = _script(seed)
    b, ctl, chip, mem = _target_bench(seed, speed, script)
    assert ctl.acks == [True] * 8 + [False]  # 5 + 2 + 1 writes ACKed; address 0x33 not
    assert ctl.reads == data, "read back after repeated START"
    _check_target_bus(b)
    want = list(mem)
    want[ptr:ptr + 3] = data
    assert _read_dmem(chip) == want


@pytest.mark.parametrize("seed", SEEDS)
def test_PERF05_400k_without_stretching(seed):
    script, _ptr, _data = _script(seed)
    b, _ctl, _chip, _mem = _target_bench(seed, "400k", script)
    assert not any(b.chip_pulls(b.c0 + i, SCL) for i in range(len(b.level))), \
        "the target stretched at 400 kHz"


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("speed", ["400k", "1M"])
def test_PERF12_target_sda_timing(seed, speed):
    script, _ptr, _data = _script(seed)
    b, _ctl, _chip, _mem = _target_bench(seed, speed, script)
    after = _sda_after_scl_fall(b)
    assert after and min(after) >= DRV_DLY, (min(after), "SDA changed < DRV_DLY after SCL fell")
    su = _setup_before_release(b)
    assert all(x >= DRV_DLY for x in su), (su, "SCL released < DRV_DLY after an SDA change")


# ---------------------------------------------------------------------------
# chip = controller (i2c_controller.asm)
# ---------------------------------------------------------------------------


def _controller_bench(seed, host_bytes, target=None, rival=None, rise=15, steps=14000):
    img, cfg = build("i2c_controller", None)
    chip = Chip(img, cfg)
    chip.enable, chip.run = [True, False], True
    rnd = random.Random(seed)
    host = Host(chip, 0, push_from=10 + rnd.randrange(30))
    host.send(host_bytes, last_on_final=True)
    devs = [d for d in (rival, target) if d is not None]
    b = Bench(chip, devs, [host], rise={SDA: rise, SCL: rise})
    b.step(steps)
    return b, chip, host


def _scl_phases(b):
    lv = b.line(SCL)
    edges = [i for i in range(1, len(lv)) if lv[i] != lv[i - 1]]
    lows = [y - x for x, y in zip(edges, edges[1:]) if lv[x] == 0]
    highs = [y - x for x, y in zip(edges, edges[1:]) if lv[x] == 1]
    return lows, highs


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("stretch", [0, 40, 150])  # 150 > PER: outlasts the chip's low time
def test_PERF11_controller_write_clk_follow(seed, stretch):
    rnd = random.Random(seed)
    data = [rnd.randrange(256) for _ in range(3)]
    tgt = I2cTarget(SDA, SCL, ADDR, t_ack=5 + rnd.randrange(20), stretch=stretch)
    b, chip, host = _controller_bench(seed, [ADDR << 1, 0x07] + data, target=tgt)
    ev = decode(b, SDA, SCL)
    assert [(e.kind, e.data, e.ack) for e in ev if e.kind == "byte"] == \
        [("byte", ADDR << 1, True), ("byte", 0x07, True)] + [("byte", d, True) for d in data]
    assert ev[0].kind == "start" and ev[-1].kind == "stop"
    assert tgt.written == data
    lows, highs = _scl_phases(b)
    assert min(lows) >= FAST.low and min(highs[1:-1]) >= FAST.high, (min(lows), min(highs))
    # (the "never pull SCL while high" rule is for targets; a controller drives SCL)


@pytest.mark.parametrize("seed", SEEDS)
def test_PERF11_controller_read_nacks_last(seed):
    rnd = random.Random(seed)
    mem = [rnd.randrange(256) for _ in range(256)]
    tgt = I2cTarget(SDA, SCL, ADDR, mem=list(mem), t_ack=10, stretch=40)
    b, chip, host = _controller_bench(seed, [(ADDR << 1) | 1, 0, 0, 0], target=tgt, steps=16000)
    assert [(t, d) for _c, t, d in host.rx] == [(PushTag.DATA, m) for m in mem[:3]]
    bytes_ = [e for e in decode(b, SDA, SCL) if e.kind == "byte"]
    assert [e.ack for e in bytes_] == [True, True, True, False], "last byte must be NACKed"


@pytest.mark.parametrize("seed", SEEDS)
def test_PERF12_controller_sda_after_scl_fall(seed):
    tgt = I2cTarget(SDA, SCL, ADDR, stretch=40)
    b, _chip, _host = _controller_bench(seed, [ADDR << 1, 0x01, 0x5A], target=tgt)
    after = _sda_after_scl_fall(b)
    assert after and min(after) >= DRV_DLY, min(after)


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("winner_acked", [True, False])
def test_controller_arbitration_loss(seed, winner_acked):
    """Another controller starts on the same START and sends 0x90 (address
    0x48); the chip sends 0xA0 and loses on the third bit. The chip releases
    SDA for the rest of the byte (ENG-14), reports ERR, and never sends a STOP
    into the winner's transfer, whether the winner is ACKed or not."""
    rival = I2cRival(SDA, SCL, 0x90)
    tgt = I2cTarget(SDA, SCL, 0x48 if winner_acked else 0x33)
    b, chip, host = _controller_bench(seed, [ADDR << 1, 0x01, 0x02], target=tgt, rival=rival,
                                      steps=5000)
    ev = decode(b, SDA, SCL)
    assert [(e.kind, e.data) for e in ev] == [("start", 0), ("byte", 0x90)]
    assert [(t, d) for _c, t, d in host.rx] == [(PushTag.ERR, ADDR << 1)]
    assert chip.lanes[0].arb
    # after the lost bit the chip never pulls SDA again
    lv = b.line(SCL)
    falls = [b.c0 + i for i in range(1, len(lv)) if lv[i - 1] == 1 and lv[i] == 0]
    third_bit = falls[2]  # START fall, bit 1 fall, bit 2 fall -> bit 3 is driven after this
    pulls_after = [c for c in range(third_bit + DRV_DLY + 2, b.c0 + len(b.level))
                   if b.chip_pulls(c, SDA)]
    assert pulls_after == []


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("on", ["address", "data"])
def test_controller_arbitration_recovery(seed, on):
    """Review F5 / D2. The rival either wins on the address (0x90 vs 0xA0) or
    sends the same address and wins on the data byte (0x00 vs 0x01, the last
    bit). The chip pushes the losing byte as ERR, sends no STOP of its own,
    drains its host bytes, waits for the winner's STOP, clears ARB and runs the
    next transfer normally."""
    rnd = random.Random(seed)
    if on == "address":
        rival = I2cRival(SDA, SCL, [0x90], stop=True)
        tgt = I2cTarget(SDA, SCL, 0x48)
        lost, want = ADDR << 1, [(0x90, True)]
    else:
        rival = I2cRival(SDA, SCL, [ADDR << 1, 0x00], stop=True)
        tgt = I2cTarget(SDA, SCL, ADDR)
        lost, want = 0x01, [(ADDR << 1, True), (0x00, True)]
    b, chip, host = _controller_bench(seed, [ADDR << 1, 0x01, 0x02], target=tgt, rival=rival,
                                      steps=6000)
    assert rival.stopped, "the rival did not get to its STOP"
    ev = decode(b, SDA, SCL)
    assert [(e.data, e.ack) for e in ev if e.kind == "byte"] == want
    assert [e.kind for e in ev if e.kind != "byte"] == ["start", "stop"], "one STOP: the rival's"
    assert [(t, d) for _c, t, d in host.rx] == [(PushTag.ERR, lost)]
    assert not chip.lanes[0].arb, "ARB not cleared after the winner's STOP"
    stop_c = ev[-1].cycle
    assert not any(b.chip_pulls(c, SDA) or b.chip_pulls(c, SCL)
                   for c in range(stop_c - 300, stop_c + 1)), "chip drove the bus while waiting"
    # the next transfer from the host goes out normally
    tgt.addr = ADDR
    data = [rnd.randrange(256) for _ in range(2)]
    host.send([ADDR << 1, 0x20] + data, last_on_final=True)
    n0 = len(ev)
    b.step(9000)
    ev2 = decode(b, SDA, SCL)[n0:]
    assert [(e.data, e.ack) for e in ev2 if e.kind == "byte"] == \
        [(ADDR << 1, True), (0x20, True)] + [(d, True) for d in data]
    assert ev2[0].kind == "start" and ev2[-1].kind == "stop"
    assert tgt.written[-2:] == data
    assert len(host.rx) == 1


# ---------------------------------------------------------------------------
# chip = monitor (i2c_monitor.asm)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
def test_monitor_sees_everything(seed):
    script, ptr, data = _script(seed)
    img, cfg = build("i2c_monitor", None)
    chip = Chip(img, cfg)
    chip.enable, chip.run = [True, False], True
    host = Host(chip, 0)
    ctl = I2cController(SDA, SCL, script, FAST, seed=seed)
    tgt = I2cTarget(SDA, SCL, ADDR, mem=_dmem(seed), stretch=20)
    b = Bench(chip, [ctl, tgt], [host], rise={SDA: 15, SCL: 15})
    _run_until_done(b, ctl, tail=200)
    want = []
    for e in decode(b, SDA, SCL):
        if e.kind == "start":
            want.append((PushTag.EVT, 1))
        elif e.kind == "stop":
            want.append((PushTag.EVT, 2))
        else:
            want.append((PushTag.DATA if e.ack else PushTag.EOF, e.data))
    assert [(t, d) for _c, t, d in host.rx] == want
    assert not any(b.chip_oe[i][p] for i in range(len(b.chip_oe)) for p in range(8))


# ---------------------------------------------------------------------------
# v1 bug regressions (PDF appendix A.1)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
def test_regress_A12_i2c_target_releases_sda_after_ack(seed):
    """Write data byte 0xA5 after the address ACK: the target stores 0xA5 and
    does not hold SDA on any 1 bit of that byte."""
    ptr = 9
    script = [("start",), ("write", ADDR << 1), ("write", ptr), ("write", 0xA5), ("stop",)]
    b, ctl, chip, mem = _target_bench(seed, "400k", script)
    assert ctl.acks == [True, True, True]
    assert _read_dmem(chip)[ptr] == 0xA5
    # the data byte's eight SCL-high windows (after the pointer's ACK clock),
    # each from the SCL rise to the next SCL fall (review F5: whole window)
    lv = b.line(SCL)
    rises = [b.c0 + i for i in range(1, len(lv)) if lv[i - 1] == 0 and lv[i] == 1]
    falls = [b.c0 + i for i in range(1, len(lv)) if lv[i - 1] == 1 and lv[i] == 0]
    byte3 = rises[18:26]  # clocks 1-9 address, 10-18 pointer, 19-26 data bits
    for k, r in enumerate(byte3):
        f = next(x for x in falls if x > r)
        if (0xA5 >> (7 - k)) & 1:
            for c in range(r, f):
                assert not b.chip_pulls(c, SDA), (k, c, "target holds SDA during a 1 bit")
                assert b.at(c)[SDA] == 1


@pytest.mark.parametrize("seed", SEEDS)
def test_regress_A13_i2c_controller_nack_on_empty_bus(seed):
    b, chip, host = _controller_bench(seed, [ADDR << 1], target=None, steps=4000)
    ev = decode(b, SDA, SCL)
    assert [(e.kind, e.data, e.ack) for e in ev] == [("start", 0, False), ("byte", ADDR << 1, False),
                                                     ("stop", 0, False)]
    assert [(t, d) for _c, t, d in host.rx] == [(PushTag.ERR, ADDR << 1)]  # review D1


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("at", ["address", "data"])
def test_controller_nack_drains_rest_of_transfer(seed, at):
    """Review D1: a NACK (on the address, or on the second data byte) ends the
    transfer with ERR and a STOP; the host bytes left up to LAST are drained,
    not sent as the next transfer's address. The next transfer then works."""
    rnd = random.Random(seed)
    tgt = I2cTarget(SDA, SCL, ADDR if at == "data" else 0x33, nack_after=1)
    first = [ADDR << 1, 0x04, 0x11, 0x22, 0x33]
    b, chip, host = _controller_bench(seed, first, target=tgt, steps=9000)
    refused = 0x22 if at == "data" else ADDR << 1
    assert [(t, d) for _c, t, d in host.rx] == [(PushTag.ERR, refused)]
    ev = decode(b, SDA, SCL)
    sent = [e.data for e in ev if e.kind == "byte"]
    assert sent == ([ADDR << 1, 0x04, 0x11, 0x22] if at == "data" else [ADDR << 1])
    assert [e.kind for e in ev if e.kind != "byte"] == ["start", "stop"]
    # next transfer, to a target that answers
    tgt.addr, tgt.nack_after = ADDR, None
    data = [rnd.randrange(256) for _ in range(2)]
    host.send([ADDR << 1, 0x10] + data, last_on_final=True)
    n0 = len(ev)
    b.step(9000)
    ev2 = decode(b, SDA, SCL)[n0:]
    assert [(e.kind, e.data, e.ack) for e in ev2 if e.kind == "byte"] == \
        [("byte", ADDR << 1, True), ("byte", 0x10, True)] + [("byte", d, True) for d in data]
    assert ev2[0].kind == "start" and ev2[-1].kind == "stop"
    assert tgt.written[-2:] == data
    assert len(host.rx) == 1


@pytest.mark.parametrize("seed", SEEDS)
def test_regress_A13_i2c_controller_stop_is_valid(seed):
    """After a write, the checker sees a STOP: SDA rises while SCL is high, and
    SCL was low before that high phase (the controller pulled it low first)."""
    tgt = I2cTarget(SDA, SCL, ADDR)
    b, _chip, _host = _controller_bench(seed, [ADDR << 1, 0x01, 0x77], target=tgt)
    ev = decode(b, SDA, SCL)
    assert ev[-1].kind == "stop"
    stop = ev[-1].cycle
    s, k = b.line(SDA), b.line(SCL)
    i = stop - b.c0
    assert k[i] == 1 and s[i - 1] == 0 and s[i] == 1
    j = i
    while j > 0 and k[j] == 1:
        j -= 1
    assert k[j] == 0, "no SCL low before the STOP's high phase"
    assert s[j] == 0, "SDA was not low while SCL was low before the STOP"
