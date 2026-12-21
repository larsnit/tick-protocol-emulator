"""VER-07: the v2 chip at its Tiny Tapeout pins, RTL or post-route netlist.

Everything goes through the SPI host link (ui_in[2:0] = SCLK, MOSI, CS_n;
uo_out[0] = MISO) the way a board would use it: STATUS and ID, CFG / IMEM /
DMEM round trips, and two reference programs loaded over SPI and run with
both threads at once (UART TX on thread 0 to uio[0], UART RX on thread 1 from
uio[4]). Expected values come from the bytes the test sends, not from the RTL.
"""

from __future__ import annotations

import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

from progs import F_CLK, build
from tick.cfg2 import THREAD0_BASE, THREAD1_BASE

ID_V2 = 0x39
CLK_NS = float(os.environ.get("CLK_NS", "20"))  # 50 MHz; the SDF runs also use 16.666 (60 MHz; the period must be an even number of ps)
SCLK_DIV = 8                    # clocks per SCLK period: the fastest HL-01 allows (f_clk/8)
GL = os.environ.get("GATES") == "yes"
BAUD_PER = 32                   # clocks per UART bit in the program test


class Host:
    """SPI mode-0 host on the TT pins (mirror of rtl2/shadow/chip.py, no ISS)."""

    def __init__(self, dut, div: int = 8) -> None:
        self.dut = dut
        self.div = div
        self.ui = 0b100           # CS_n high, SCLK low

    async def idle(self, n: int) -> None:
        for _ in range(n):
            await FallingEdge(self.dut.clk)

    def _set(self, sclk=None, mosi=None, cs_n=None) -> None:
        if sclk is not None:
            self.ui = (self.ui & ~1) | sclk
        if mosi is not None:
            self.ui = (self.ui & ~2) | (mosi << 1)
        if cs_n is not None:
            self.ui = (self.ui & ~4) | (cs_n << 2)
        self.dut.ui_in.value = self.ui

    async def xfer(self, tx: list[int]) -> list[int]:
        half = self.div // 2
        self._set(sclk=0, mosi=(tx[0] >> 7) & 1, cs_n=0)
        await self.idle(4)
        rx = [0] * len(tx)
        for k in range(len(tx) * 8):
            byte, bit = divmod(k, 8)
            self._set(mosi=(tx[byte] >> (7 - bit)) & 1)
            await self.idle(half)
            rx[byte] |= (int(self.dut.uo_out.value) & 1) << (7 - bit)
            self._set(sclk=1)
            await self.idle(half)
            self._set(sclk=0)
        await self.idle(4)
        self._set(cs_n=1)
        await self.idle(5)
        return rx

    async def nop(self) -> int:
        return (await self.xfer([0x00]))[0]

    async def cfg_write(self, addr: int, data: list[int]) -> None:
        await self.xfer([0x01, addr] + list(data))

    async def cfg_read(self, addr: int, n: int) -> list[int]:
        return (await self.xfer([0x02, addr, 0x00] + [0] * n))[3:]

    async def imem_write(self, waddr: int, words: list[int]) -> None:
        tx = [0x03, waddr]
        for w in words:
            tx += [(w >> 8) & 0xFF, w & 0xFF]
        await self.xfer(tx)

    async def imem_read(self, waddr: int, n: int) -> list[int]:
        rx = await self.xfer([0x04, waddr, 0x00] + [0] * (2 * n))
        return [(rx[3 + 2 * i] << 8) | rx[4 + 2 * i] for i in range(n)]

    async def dmem_write(self, addr: int, data: list[int]) -> None:
        await self.xfer([0x05, addr] + list(data))

    async def dmem_read(self, addr: int, n: int) -> list[int]:
        return (await self.xfer([0x06, addr, 0x00] + [0] * n))[3:]

    async def push(self, t: int, data: list[int], last: bool = False) -> None:
        await self.xfer([0x10 | (t << 2) | int(last)] + list(data))

    async def pull(self, t: int, n: int) -> list:
        rx = await self.xfer([0x20 | t, 0x00] + [0] * (2 * n))
        out = []
        for i in range(n):
            tag, data = rx[2 + 2 * i], rx[3 + 2 * i]
            out.append((tag & 3, data) if tag & 0x80 else None)
        return out


async def start(dut, div: int = 8) -> Host:
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 0b100
    dut.uio_in.value = 0xFF
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    return Host(dut, div)


@cocotb.test()
async def test_status_id_and_reset_state(dut):
    """HL-01, HL-03, CFG-04, CFG-08: STATUS after reset, ID, FIFO levels, all
    outputs idle (reset reaches every output)."""
    h = await start(dut)
    assert int(dut.uio_oe.value) == 0, "pads must be inputs after reset"
    assert int(dut.uo_out.value) & 0xFE == 0
    st = await h.nop()
    assert st & 0x03 == 0x01, f"STATUS {st:#04x}"
    assert await h.cfg_read(0x05, 1) == [ID_V2]
    regs = await h.cfg_read(0x00, 8)
    assert regs[2] == 8 and regs[6] == 8, regs       # TX_FREE0/1
    assert regs[3] == 0 and regs[7] == 0, regs       # RX_COUNT0/1


@cocotb.test()
async def test_cfg_imem_dmem_roundtrip(dut):
    """HL-01, HL-02, IMEM-01, DMEM-01 at the fastest SCLK the host link takes."""
    h = await start(dut, div=SCLK_DIV)
    rng = random.Random(7)
    blk = [rng.randrange(256) for _ in range(0x1E)]
    await h.cfg_write(THREAD1_BASE, blk)
    back = await h.cfg_read(THREAD1_BASE, 0x20)
    assert back[0x1E:] == [0, 0]
    words = [rng.randrange(1 << 16) for _ in range(128)]
    for a in range(0, 128, 32):
        await h.imem_write(a, words[a:a + 32])
    assert await h.imem_read(0, 128) == words
    data = [rng.randrange(256) for _ in range(64)]
    await h.dmem_write(0, data)
    assert await h.dmem_read(0, 64) == data
    assert await h.dmem_read(62, 4) == data[62:] + data[:2]


def uart_bits(byte: int) -> list[int]:
    return [0] + [(byte >> i) & 1 for i in range(8)] + [1]


@cocotb.test()
async def test_uart_tx_and_rx_programs(dut):
    """Reference programs uart_tx (thread 0) and uart_rx (thread 1) loaded and
    run over SPI, both threads at once: TX bytes are decoded at uio_out[0],
    RX bytes sent into uio_in[4] come back through PULL."""
    h = await start(dut, div=SCLK_DIV)
    img, cfg = build("uart_tx", "uart_rx", params={"baud": F_CLK / BAUD_PER})
    words = list(img.words)
    for a in range(0, len(words), 32):
        await h.imem_write(a, words[a:a + 32])
    raw = cfg.to_bytes()
    await h.cfg_write(THREAD0_BASE, list(raw[THREAD0_BASE:THREAD0_BASE + 0x1E]))
    await h.cfg_write(THREAD1_BASE, list(raw[THREAD1_BASE:THREAD1_BASE + 0x1E]))
    await h.cfg_write(0x00, [0x03])                  # ENABLE both threads
    await h.cfg_write(0x01, [0x01])                  # CTRL.RUN
    assert await h.nop() & 0x80, "RUN"
    await h.idle(20)
    assert int(dut.uio_oe.value) & 0x11 == 0x01, f"uio_oe {int(dut.uio_oe.value):#04x}"
    assert int(dut.uio_out.value) & 1 == 1, "TX idles high"

    tx_bytes = [0x55, 0xA3, 0x00, 0xFF]
    rx_bytes = [0x3C, 0x81, 0x7E]
    seen: list[int] = []

    async def tx_monitor() -> None:
        """Decode 8N1 at uio_out[0], sampling mid-bit."""
        while len(seen) < len(tx_bytes):
            await FallingEdge(dut.clk)
            if int(dut.uio_out.value) & 1:
                continue
            await h.idle(BAUD_PER // 2)
            assert int(dut.uio_out.value) & 1 == 0, "start bit"
            b = 0
            for i in range(8):
                await h.idle(BAUD_PER)
                b |= (int(dut.uio_out.value) & 1) << i
            await h.idle(BAUD_PER)
            assert int(dut.uio_out.value) & 1 == 1, "stop bit"
            seen.append(b)

    async def rx_driver() -> None:
        for byte in rx_bytes:
            for bit in uart_bits(byte):
                dut.uio_in.value = 0xEF | (bit << 4)
                await h.idle(BAUD_PER)
            await h.idle(BAUD_PER)
        dut.uio_in.value = 0xFF

    mon = cocotb.start_soon(tx_monitor())
    drv = cocotb.start_soon(rx_driver())
    await h.push(0, tx_bytes, last=True)
    await drv
    await mon
    assert seen == tx_bytes, f"TX {seen} != {tx_bytes}"
    await h.idle(4 * BAUD_PER)
    got = await h.pull(1, len(rx_bytes) + 1)
    assert [g[1] for g in got[:3] if g] == rx_bytes and got[3] is None, got
    st = await h.nop()
    assert st & 0x80, f"still running, STATUS {st:#04x}"
