"""Gate 5: the host library (sw/tick/host2.py) end to end.

Everything the host does goes through ``TickHost``: probe, load (IMEM with
read-back, DMEM, both configuration blocks with read-back, ENABLE, RUN),
flow-controlled send, receive, halt, DMEM read. The example programs of
sw/programs/v2 are built from their config headers (tick.program2) and talk
to the bus models of verification/bus on the protocol pads.

Each test runs twice:
  * ``rtl``: the full chip (tk2_chip) through its SPI pins, ISS in lockstep
    every cycle (rtl2/shadow/chip.py), pads taken from the RTL;
  * ``model``: the ISS behind tick.host2_model.ModelTransport.
"""

from __future__ import annotations

import random

import pytest

from tick import host2 as H
from tick.iss2 import Core
from tick.program2 import build
from bus.i2c import FAST, I2cController, I2cTarget, decode
from bus.spi import SpiController, SpiTarget
from bus.uart import UartSender, decode_line

from hostlib.benches import model_target, rtl_target

F = 50e6
TARGETS = ["model", "rtl"]


def target(kind, **kw):
    return rtl_target(**kw) if kind == "rtl" else model_target(**kw)


def boot(kind, t0, t1=None, params=None, dmem=None, preload=None, **kw):
    tgt = target(kind, **kw)
    h = H.TickHost(tgt)
    assert h.probe() == H.ID_V2
    p = build(t0, t1, params, f_clk=F)
    h.load(p.words, p.cfg_bytes(), dmem=dmem, enable=p.enable_mask(), preload=preload)
    st = h.nop()
    assert st & H.ST_RUN and not st & (H.ST_ERR | H.ST_LINKERR), H.status_str(st)
    return tgt, h


def err_bytes(tgt):
    return [Core._err_byte(tgt.chip.core.threads[t], tgt.chip.lanes[t]) for t in range(2)]


def finish(tgt, h, known_err=(0, 0)):
    """No link error; the core error bytes (from the ISS, which the rtl run
    keeps in lockstep with the RTL) are exactly ``known_err``; STATUS.ERR
    agrees."""
    st = h.nop()
    assert not st & H.ST_LINKERR, H.status_str(st)
    assert h.linkerr() == 0
    assert err_bytes(tgt) == list(known_err)
    assert bool(st & H.ST_ERR) == any(known_err), H.status_str(st)


@pytest.mark.parametrize("kind", TARGETS)
def test_uart_full_duplex(kind):
    """uart_tx on T0 (pad 0), uart_rx on T1 (pad 4), 3.125 Mbaud (f/16)."""
    rnd = random.Random(1)
    tx = [rnd.randrange(256) for _ in range(20)]       # more than two FIFOs' worth
    rx = [rnd.randrange(256) for _ in range(6)]
    tgt, h = boot(kind, "uart_tx", "uart_rx", {"baud": F / 16})
    tgt.attach(UartSender(4, 16.0 * 1.02, rx, start=30.0, phase=0.4))
    h.send(0, tx)
    got = h.recv_until(1, n=len(rx))
    tgt.idle(16 * 10 * 10)
    frames = decode_line(tgt.bus.line(0), 16.0)
    assert [f.data for f in frames] == tx
    assert all(f.framing_ok for f in frames)
    assert got == [(H.TAG_DATA, d) for d in rx]
    # uart_tx.asm never takes its XFER results, so from the second frame on
    # ENG-07 sets the sticky OVERRUN (ERR bit 2) of T0 (also in the model-only
    # tests: a program finding, see the gate 5 report).
    finish(tgt, h, known_err=(0x04, 0))


@pytest.mark.parametrize("kind", TARGETS)
@pytest.mark.parametrize("mode", [0, 3])
def test_spi_controller(kind, mode):
    """spi_controller on T0 (MOSI 0, MISO 1, SCLK 2, CS 3) at f/10; the host
    sends the bytes with LAST on the final one and receives the replies."""
    rnd = random.Random(mode)
    out = [rnd.randrange(256) for _ in range(6)]
    replies = [rnd.randrange(256) for _ in range(6)]
    tgt, h = boot(kind, "spi_controller", None,
                  {"cpol": mode >> 1, "cpha": mode & 1, "per": 5.0, "smp_dly": 0})
    dev = tgt.attach(SpiTarget(cs=3, sclk=2, mosi=0, miso=1, cpol=mode >> 1, cpha=mode & 1,
                               replies=list(replies), t_co=1.0, phase=0.3))
    h.send(0, out, last=True)
    got = h.recv_until(0, n=len(out))
    tgt.idle(200)
    assert dev.received == out
    assert got == [(H.TAG_DATA, r) for r in replies]
    assert tgt.bus.line(3)[-1] == 1, "CS released"
    # spi_controller.asm ends each transfer with sticky MISS (ERR bit 0) on T0,
    # also in the model-only reference flow (test_proto_spi): a program finding.
    finish(tgt, h, known_err=(0x01, 0))


@pytest.mark.parametrize("kind", TARGETS)
def test_spi_target(kind):
    """spi_target on T0 (MISO 0, MOSI 1, SCLK 2, CS 3), mode 0, controller at
    f/10. The host queues the replies first, then reads MOSI bytes + EOF."""
    rnd = random.Random(7)
    mosi = [rnd.randrange(256) for _ in range(5)]
    replies = [rnd.randrange(256) for _ in range(5)]
    # the program takes its first reply at once (PULL.NB): preload them
    tgt, h = boot(kind, "spi_target", None, {"cpol": 0, "cpha": 0}, preload={0: replies})
    ctl = tgt.attach(SpiController(cs=3, sclk=2, mosi=1, miso=0, cpol=0, cpha=0, half=5.0,
                                   frames=[mosi], start=40.0, phase=0.6))
    got = h.recv_until(0, tag=H.TAG_EOF)
    tgt.idle(50)
    assert ctl.read[0] == replies
    assert got == [(H.TAG_DATA, d) for d in mosi] + [(H.TAG_EOF, got[-1][1])]
    # the program pre-fetches a reply for a next byte that never comes: sticky
    # UNDER (ERR bit 1), as in the model-only reference flow (test_proto_spi).
    finish(tgt, h, known_err=(0x02, 0))


ADDR = 0x50
SDA, SCL = 0, 1
RISE = {SDA: 15, SCL: 15}


@pytest.mark.parametrize("kind", TARGETS)
def test_i2c_controller_write_then_read(kind):
    rnd = random.Random(3)
    data = [rnd.randrange(256) for _ in range(3)]
    mem = [rnd.randrange(256) for _ in range(256)]
    want_read = mem[0x0A:0x0D]
    tgt, h = boot(kind, "i2c_controller", None, rise=RISE)
    dev = tgt.attach(I2cTarget(SDA, SCL, ADDR, mem=mem, t_ack=8, stretch=40))
    h.send(0, [ADDR << 1, 0x07] + data, last=True)       # write: pointer 7, 3 bytes
    for _ in range(40):                                  # 5 bytes at ~400 kHz
        if len(dev.written) == len(data):
            break
        tgt.idle(500)
    tgt.idle(1500)                                       # STOP
    assert dev.written == data
    h.send(0, [(ADDR << 1) | 1, 0, 0, 0], last=True)     # read 3 bytes
    got = h.recv_until(0, n=3)
    tgt.idle(600)
    # the target's pointer moved past the written bytes: the read starts at 0x0A
    assert got == [(H.TAG_DATA, m) for m in want_read]
    ev = [e for e in decode(tgt.bus, SDA, SCL) if e.kind == "byte"]
    assert [e.ack for e in ev] == [True] * 5 + [True, True, True, False], "last read NACKed"
    finish(tgt, h)


@pytest.mark.parametrize("kind", TARGETS)
def test_i2c_target_with_dmem(kind):
    """i2c_target at 0x50 serving DMEM: the host loads DMEM, a controller writes
    3 bytes and reads them back; the host halts and reads DMEM over the link."""
    rnd = random.Random(5)
    mem = [rnd.randrange(256) for _ in range(64)]
    ptr = 17
    data = [rnd.randrange(256) for _ in range(3)]
    tgt, h = boot(kind, "i2c_target", None, dmem=mem, rise=RISE)
    script = ([("start",), ("write", ADDR << 1), ("write", ptr)] + [("write", d) for d in data]
              + [("stop",), ("start",), ("write", ADDR << 1), ("write", ptr), ("rstart",),
                 ("write", (ADDR << 1) | 1), ("read", True), ("read", True), ("read", False),
                 ("stop",)])
    ctl = tgt.attach(I2cController(SDA, SCL, script, FAST, seed=5, start_at=40))
    for _ in range(200):
        if ctl.done:
            break
        h.nop()                       # host link traffic while the bus runs
        tgt.idle(200)
    assert ctl.done
    assert ctl.acks == [True] * 8 and ctl.reads == data
    finish(tgt, h)
    h.halt()
    want = list(mem)
    want[ptr:ptr + 3] = data
    assert list(h.dmem_read(0, 64)) == want


@pytest.mark.parametrize("kind", TARGETS)
def test_PERF06_uart_tx_sustained_through_host_link(kind):
    """PERF-06 through the host link: 48 bytes at 2 Mbaud (f/25) sent with the
    library's flow-controlled send (TX_FREE poll + PUSH, SCLK f/8): after the
    first frame they leave back to back, so the host link keeps up. (The second
    byte reaches the FIFO one SPI byte after the first, after the program's
    "more data?" test, so frame 2 starts about 34 cycles late.)"""
    div = 25
    rnd = random.Random(9)
    tx = [rnd.randrange(256) for _ in range(48)]
    tgt, h = boot(kind, "uart_tx", None, {"baud": F / div})
    c0 = tgt.chip.cycle
    h.send(0, tx)
    sent_at = tgt.chip.cycle
    tgt.idle(div * 10 * 10)
    frames = decode_line(tgt.bus.line(0), float(div))
    assert [f.data for f in frames] == tx
    starts = [f.start for f in frames]
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert gaps[0] < 10 * div + 64, gaps[0]
    assert all(abs(g - 10 * div) <= 1 for g in gaps[1:]), gaps
    # host-link payload rate needed vs. achieved (bytes per chip cycle)
    assert len(tx) / (sent_at - c0) > 1 / (10 * div)
