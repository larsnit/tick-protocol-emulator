"""Gate 5: PERF-09, host-link throughput as in host-link spec v0.2
(docs/isa.md "Electrical and timing"): at SCLK = f_clk/10, about 600 kB/s of
pushes and about 300 k entries/s of pulls at 50 MHz; SCLK = f_clk/8 is the
maximum (HL-01).

Full RTL chip with the ISS in lockstep (rtl2.shadow.chip.ChipBench), every
transaction checked at SPI level against the operations the RTL decoded.
Thread 0 drains its FIFO (PULL / JMP), thread 1 fills its FIFO (PUSH / JMP),
so long transactions run at the link's own speed.
"""

from __future__ import annotations

import pytest

from tick.assembler import link_threads

from rtl2.shadow.chip import ChipBench
from rtl2.test_chip_spi import configure, thread_cfg

F_CLK = 50e6
SINK = "start: PULL r0\n JMP AL, start\n"
SOURCE = "start: LDI r1, 0x5A\n loop: PUSH r1, DATA\n JMP AL, loop\n"
N = 64


def _chip(div):
    img = link_threads([SINK, SOURCE])
    b = ChipBench(sclk_div=div)
    b.load_image(img)
    configure(b, thread_cfg(0, img.symbols["t1_start"]))
    b.cfg_write(0x00, [0x03])
    b.cfg_write(0x01, [0x01])
    b.idle(40)
    return b


@pytest.mark.parametrize("div,push_min,pull_min", [(10, 590e3, 295e3), (8, 740e3, 370e3)])
def test_PERF09_link_throughput(div, push_min, pull_min):
    b = _chip(div)
    data = [(i * 37) & 0xFF for i in range(N)]
    c0 = b.cycles
    b.push(0, data)                       # one transaction, N bytes
    push_rate = N / (b.cycles - c0) * F_CLK
    c0 = b.cycles
    got = b.pull(1, N)                    # one transaction, N entries
    pull_rate = N / (b.cycles - c0) * F_CLK
    assert all(g == (0, 0x5A) for g in got), "the source kept its FIFO non-empty"
    assert b.chip.linkerr == 0, "no overflow, no abort"
    print(f"SCLK f/{div}: push {push_rate / 1e3:.0f} kB/s, pull {pull_rate / 1e3:.0f} k entries/s")
    assert push_rate >= push_min, push_rate
    assert pull_rate >= pull_min, pull_rate
