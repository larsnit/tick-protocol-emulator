"""VER-07: the v2 chip at its Tiny Tapeout pins, RTL or post-route netlist.

Everything goes through the SPI host link (ui_in[2:0] = SCLK, MOSI, CS_n;
uo_out[0] = MISO) the way a board would use it: STATUS and ID, CFG / IMEM /
DMEM round trips, and reference programs loaded over SPI and run with both
threads at once: UART TX and RX; the SPI controller in modes 0 and 3 (engine
clock generated on a pad) against an SPI target model; the I2C controller on
thread 0 and the I2C target on thread 1 on one open-drain bus with a device
that stretches SCL (open-drain pads, CLK_FOLLOW, pin-edge ticks, traps).
Expected values come from the bytes the test sends and from the protocol
rules (SPI mode, I2C START/STOP, ACK, t_LOW / t_HIGH), not from the RTL or
the ISS.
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


async def load(h: Host, img, cfg, threads: int) -> None:
    """IMEM, both threads' configuration, ENABLE (bit mask), RUN."""
    words = list(img.words)
    for a in range(0, len(words), 32):
        await h.imem_write(a, words[a:a + 32])
    raw = cfg.to_bytes()
    await h.cfg_write(THREAD0_BASE, list(raw[THREAD0_BASE:THREAD0_BASE + 0x1E]))
    await h.cfg_write(THREAD1_BASE, list(raw[THREAD1_BASE:THREAD1_BASE + 0x1E]))
    await h.cfg_write(0x00, [threads])               # ENABLE
    await h.cfg_write(0x01, [0x01])                  # CTRL.RUN
    assert await h.nop() & 0x80, "RUN"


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


# ---------------------------------------------------------------------------
# SPI controller with the engine clock on a pad (ENG clock generation, CPOL /
# CPHA, push-pull pads, sampling of an external MISO)
# ---------------------------------------------------------------------------
SPI_PER = 5                     # ticks of 5 clocks: SCLK = f/10, two ticks per bit


@cocotb.test()
async def test_spi_controller_modes_0_and_3(dut):
    """spi_controller on thread 0 (uio0 MOSI, uio1 MISO, uio2 SCLK, uio3 CS)
    against an SPI target model, mode 0 then mode 3 (thread re-enabled with
    the new CLKCFG). Checks at the pads: SCLK idles at CPOL, period 2*PER, 8
    clocks per byte inside CS low; MOSI stable at every sampling edge and
    decoded to the pushed bytes; the model's MISO bytes come back by PULL."""
    h = await start(dut, div=SCLK_DIV)
    for mode, (cpol, cpha) in ((0, (0, 0)), (3, (1, 1))):
        img, cfg = build("spi_controller", None,
                         params={"per": float(SPI_PER), "cpol": cpol, "cpha": cpha, "smp_dly": 0})
        if mode == 0:
            await load(h, img, cfg, 0x01)
        else:
            await h.cfg_write(0x00, [0x00])          # disable thread 0, reconfigure, enable
            raw = cfg.to_bytes()
            await h.cfg_write(THREAD0_BASE, list(raw[THREAD0_BASE:THREAD0_BASE + 0x1E]))
            await h.cfg_write(0x00, [0x01])
        await h.idle(20)
        oe = int(dut.uio_oe.value) & 0x0F
        assert oe == 0b1101, f"mode {mode}: uio_oe {oe:#06b} (MOSI, SCLK, CS out; MISO in)"
        out = int(dut.uio_out.value)
        assert (out >> 2) & 1 == cpol and (out >> 3) & 1 == 1, f"mode {mode}: idle SCLK/CS {out:#04x}"

        tx = [0xA5, 0x3C, 0x0F]
        replies = [0x5A, 0xC3, 0xF0] if mode == 0 else [0x96, 0x01, 0x7E]
        st = {"mosi": [], "edges": [], "done": False, "err": []}

        async def target() -> None:
            """Mode (cpol, cpha) SPI target at the pads: samples MOSI on the
            sampling edge, puts the next MISO bit out on the shift edge (CPHA 0:
            the first bit when CS falls)."""
            miso_bits = [(b >> (7 - i)) & 1 for b in replies for i in range(8)]
            k = 0
            cyc = 0
            prev = int(dut.uio_out.value)
            cs_low = False
            while not st["done"]:
                await FallingEdge(dut.clk)
                cyc += 1
                out = int(dut.uio_out.value)
                sclk, cs, mosi = (out >> 2) & 1, (out >> 3) & 1, out & 1
                psclk, pcs, pmosi = (prev >> 2) & 1, (prev >> 3) & 1, prev & 1
                prev = out
                if pcs and not cs:
                    cs_low = True
                    if psclk != cpol or sclk != cpol:
                        st["err"].append("SCLK not at CPOL when CS fell")
                    if cpha == 0:
                        dut.uio_in.value = 0xFD | (miso_bits[k] << 1)
                        k += 1
                elif cs and not pcs:
                    cs_low = False
                    if sclk != cpol:
                        st["err"].append("SCLK not at CPOL when CS rose")
                elif cs_low and sclk != psclk:
                    st["edges"].append(cyc)
                    leading = sclk != cpol
                    if leading == (cpha == 0):           # sampling edge
                        if mosi != pmosi:
                            st["err"].append(f"MOSI changed at a sampling edge (cycle {cyc})")
                        st["mosi"].append(mosi)
                    elif k < len(miso_bits):             # shift edge
                        dut.uio_in.value = 0xFD | (miso_bits[k] << 1)
                        k += 1
                elif not cs_low and sclk != psclk:
                    st["err"].append("SCLK moved with CS high")
            dut.uio_in.value = 0xFF

        dut.uio_in.value = 0xFF
        tgt = cocotb.start_soon(target())
        await h.push(0, tx, last=True)
        for _ in range(200):
            await h.idle(10)
            if len(st["mosi"]) >= 24 and (int(dut.uio_out.value) >> 3) & 1:
                break
        await h.idle(10)
        st["done"] = True
        await tgt
        assert not st["err"], f"mode {mode}: {st['err'][:5]}"
        bits = st["mosi"]
        assert len(bits) == 24, f"mode {mode}: {len(bits)} sampling edges"
        got = [int("".join(map(str, bits[8 * i:8 * i + 8])), 2) for i in range(3)]
        assert got == tx, f"mode {mode}: MOSI {got} != {tx}"
        e = st["edges"]
        assert len(e) == 48, f"mode {mode}: {len(e)} SCLK edges"
        halves = {b - a for a, b in zip(e, e[1:])}
        dut._log.info(f"SPI mode {mode}: {len(e)} SCLK edges, half periods {halves}, MOSI {[hex(x) for x in got]}")
        assert halves == {SPI_PER}, f"mode {mode}: SCLK half periods {halves} cycles"
        pulled = await h.pull(0, 4)
        assert [p[1] for p in pulled[:3] if p and p[0] == 0] == replies and pulled[3] is None, \
            f"mode {mode}: pulled {pulled}"


# ---------------------------------------------------------------------------
# I2C: controller (thread 0) and target (thread 1) on one open-drain bus, plus
# a device that stretches SCL after every ACK
# ---------------------------------------------------------------------------
I2C_PER = 66                     # controller tick: SCL low and high 66 clocks (~380 kHz)
STRETCH = 120                    # clocks the bus device holds SCL low after each ACK
T_LOW_MIN = 65                   # I2C Fast-mode t_LOW >= 1.3 us (65 clocks at 50 MHz)
T_HIGH_MIN = 30                  # I2C Fast-mode t_HIGH >= 0.6 us


def i2c_decode(trace: list[tuple[int, int]]):
    """Bus trace (SCL, SDA per clock) -> transactions [[(byte, ack), ...]],
    protocol errors, and the SCL low / high widths inside transactions."""
    txns, errs, lows, highs = [], [], [], []
    cur = None
    bits: list[int] = []
    edge = None                  # (cycle, level) of the last SCL edge inside a transaction
    for i in range(1, len(trace)):
        (pscl, psda), (scl, sda) = trace[i - 1], trace[i]
        if pscl and scl and psda != sda:
            if not sda:                              # START
                if cur is not None:
                    errs.append(f"repeated START at {i}")
                cur, bits, edge = [], [], None
            else:                                    # STOP
                if cur is None:
                    errs.append(f"STOP without START at {i}")
                elif bits not in ([], [0]):              # [0]: the SCL rise before STOP
                    errs.append(f"STOP after bits {bits} at {i}")
                else:
                    txns.append(cur)
                cur, edge = None, None
            continue
        if cur is None or scl == pscl:
            continue
        if edge is not None:
            (lows if pscl == 0 else highs).append(i - edge)
        edge = i
        if scl:                                      # rising edge: sample SDA
            bits.append(sda)
            if len(bits) == 9:
                byte = int("".join(map(str, bits[:8])), 2)
                cur.append((byte, bits[8] == 0))
                bits = []
    return txns, errs, lows, highs


@cocotb.test()
async def test_i2c_controller_and_target_with_stretching(dut):
    """i2c_controller (thread 0, SDA uio0, SCL uio1) writes to and reads from
    i2c_target (thread 1, SDA uio4, SCL uio5, register map in DMEM) on one
    wired-AND bus built here; a third device holds SCL low for STRETCH clocks
    after every ACK. Checked on the bus: START / STOP, the address and data
    bytes with their ACK / NACK, SDA stable while SCL is high, t_LOW and
    t_HIGH; the written bytes in DMEM and the read bytes pulled from thread 0."""
    h = await start(dut, div=SCLK_DIV)
    img, cfg = build("i2c_controller", "i2c_target",
                     params0={"sda_pad": 0, "scl_pad": 1, "per": float(I2C_PER)},
                     params1={"sda_pad": 4, "scl_pad": 5})
    await h.dmem_write(0x20, [0x96, 0x3E])
    bus = {"trace": [], "done": False, "stretches": 0, "stops": 0}

    async def wire() -> None:
        """Open-drain bus: a pad pulls low when its OE is set and its output
        is 0; the line is high unless someone pulls. Pads 0/4 = SDA, 1/5 =
        SCL. Holds SCL low for STRETCH clocks after each 9th SCL fall."""
        hold = 0
        nbits = 0
        scl = sda = 1
        while not bus["done"]:
            await FallingEdge(dut.clk)
            oe, out = int(dut.uio_oe.value), int(dut.uio_out.value)
            pull = oe & ~out
            nsda = 0 if pull & 0x11 else 1
            nscl = 0 if (pull & 0x22) or hold else 1
            if scl and nscl and sda and not nsda:
                nbits = 0                            # START
            if scl and nscl and not sda and nsda:
                bus["stops"] += 1                    # STOP
            if scl and not nscl:
                if nbits and nbits % 9 == 0:
                    hold = STRETCH
                    bus["stretches"] += 1
                    nscl = 0
            if not scl and nscl:
                nbits += 1
            if hold:
                hold -= 1
            scl, sda = nscl, nsda
            bus["trace"].append((scl, sda))
            dut.uio_in.value = 0xCC | (sda << 0) | (scl << 1) | (sda << 4) | (scl << 5)

    dut.uio_in.value = 0xFF
    w = cocotb.start_soon(wire())
    await load(h, img, cfg, 0x03)

    async def transfer(data: list[int], n_txn: int) -> None:
        await h.push(0, data, last=True)
        for _ in range(400):
            await h.idle(50)
            if bus["stops"] >= n_txn:
                return
        raise AssertionError(f"I2C transaction {n_txn} did not finish")

    await transfer([0xA0, 0x10, 0x5A, 0xC3], 1)      # write 5A C3 to registers 0x10, 0x11
    await transfer([0xA0, 0x20], 2)                  # pointer = 0x20
    await transfer([0xA1, 0x00, 0x00], 3)            # read two bytes
    await h.idle(200)
    bus["done"] = True
    await w

    txns, errs, lows, highs = i2c_decode(bus["trace"])
    assert not errs, errs[:5]
    assert txns == [
        [(0xA0, True), (0x10, True), (0x5A, True), (0xC3, True)],
        [(0xA0, True), (0x20, True)],
        [(0xA1, True), (0x96, True), (0x3E, False)],  # controller NACKs the last byte read
    ], txns
    dut._log.info(f"I2C: {sum(len(t) for t in txns)} bytes, {bus['stretches']} stretches, t_LOW {min(lows)}..{max(lows)}, t_HIGH {min(highs)}..{max(highs)} clocks")
    assert bus["stretches"] >= 9, bus["stretches"]
    assert min(lows) >= T_LOW_MIN, f"t_LOW {min(lows)} clocks"
    assert min(highs) >= T_HIGH_MIN, f"t_HIGH {min(highs)} clocks"
    assert max(lows) >= STRETCH, "the stretched low periods must show on the bus"
    pulled = await h.pull(0, 3)
    assert [p[1] for p in pulled[:2] if p and p[0] == 0] == [0x96, 0x3E] and pulled[2] is None, pulled
    await h.cfg_write(0x00, [0x00])                  # DMEM-03: host DMEM access only with threads disabled
    assert await h.dmem_read(0x10, 2) == [0x5A, 0xC3]
