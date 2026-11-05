"""uart_tx / uart_rx programs via HostLink with ISS lockstep and checkers."""

from __future__ import annotations

from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, FallingEdge, Timer

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, MissPolicy, PinMode, TickSource, assemble
from tick.cfg import dict_to_bytes
from tick.host_link import HostLink
from tick.isa import *
from lib.lockstep_harness import start_run, rtl_pads, UO_RUN_LEAD_CYCLES, lockstep_pins, rtl_run_pad_trace
from lib.rtl_only import RTL_ONLY
from lib.lockstep import lockstep_ext
from lib.pads import pin_pair, pin0_trace, iss_pad_trace
from lib.host_fifo import pop_host_word, pop_host_data
from checkers.uart import decode_uart_frame, falling_edges


PER__uart_tx_0x55_iss_rtl_check_uart = 8


N_CYC__uart_tx_0x55_iss_rtl_check_uart = 200


def _uart_tx_cfg(per: float = 8.0):
    return {
        "per": per,
        "phase": 0,
        "tick_source": TickSource.TIMER,
        "msb_first": False,
        "dout_lp": 0,
        "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}],
        "events": [{"kind": EventKind.HOST_DATA}],
    }


def _pin0_trace(pads: list[tuple[int, int]]) -> list[int]:
    """Idle-high when OE off (UART line released)."""
    return [(out & 1) if (oe & 1) else 1 for out, oe in pads]


@cocotb.test()
async def uart_tx_0x55_iss_rtl_check_uart(dut):
    """PUSH 0x55 LAST → ISS/RTL pad lockstep; both decode as 8N1 0x55."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "uart_tx.asm").read_text())
    cfg = _uart_tx_cfg(float(PER__uart_tx_0x55_iss_rtl_check_uart))
    host_word = 0x55 | 0x100  # LAST
    ext = [0x00] * N_CYC__uart_tx_0x55_iss_rtl_check_uart

    m = Machine()
    m.load(img, [cfg])
    m.host_push(host_word & 0xFF, last=True)
    iss_pads: list[tuple[int, int]] = []
    for cy in range(N_CYC__uart_tx_0x55_iss_rtl_check_uart):
        m.phys_ext = [(ext[cy] >> p) & 1 for p in range(8)]
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        iss_pads.append((out, oe))

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(img)
    await host.push(0x55, last=True)
    dut.uio_in.value = 0
    # Timer TX: registered pads match ISS on the same execute index (align=0).
    await start_run(host, dut)
    rtl_pads_t: list[tuple[int, int]] = []
    for cy in range(N_CYC__uart_tx_0x55_iss_rtl_check_uart):
        dut.uio_in.value = ext[cy]
        await RisingEdge(dut.clk)
        rtl_pads_t.append(rtl_pads(dut))

    for i, (io, ie) in enumerate(iss_pads):
        ro, re = rtl_pads_t[i]
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={i} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
        )

    iss_trace = _pin0_trace(iss_pads)
    rtl_trace = _pin0_trace(rtl_pads_t)
    for name, tr in (("ISS", iss_trace), ("RTL", rtl_trace)):
        edges = falling_edges(tr)
        assert edges, f"{name}: no UART start bit"
        assert decode_uart_frame(tr, edges[0], PER__uart_tx_0x55_iss_rtl_check_uart) == 0x55, name


# Soft WAIT tc=rearm on start-edge completion; wake only defers next insn.
PER = 8


def _uart_rx_cfg(per: float = 8.0):
    return {
        "per": per,
        "phase": int(per) // 2,
        "tick_source": TickSource.TIMER,
        "msb_first": False,
        "dout_lp": 0,
        "din_lp": 0,
        "pins": [{"physical": 0, "mode": PinMode.INPUT, "idle": 1}],
        "events": [
            {"kind": EventKind.EDGE_FALL, "pin": 0, "latched": True},
            {"kind": EventKind.LEVEL_HIGH, "pin": 0},
        ],
    }


def _frame_levels(byte: int, per: int, *, stop: int = 1) -> list[int]:
    bits = [0] + [((byte >> i) & 1) for i in range(8)] + [stop]
    levels = []
    for b in bits:
        levels.extend([b] * per)
    return levels


async def _pop_rx(host: HostLink) -> int | None:
    """Pop one core→host word (10-bit) via HostLink."""
    got = await host.pull()
    if got is None:
        return None
    tag, data = got
    return (data & 0xFF) | ((tag & 3) << 8)


def _iss_word(w) -> int:
    return (w.data & 0xFF) | ((int(w.tag) & 3) << 8)


@cocotb.test()
async def uart_rx_normal_and_back_to_back(dut):
    """uart_rx.asm: normal + back-to-back PER=8 frames match ISS host FIFO."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "uart_rx.asm").read_text())
    cfg = _uart_rx_cfg(float(PER))
    payload = [0x55, 0x00, 0xFF, 0xA5]
    levels = [1] * 16
    for b in payload:
        levels.extend(_frame_levels(b, PER))
    levels.extend([1] * (PER * 8))

    m = Machine()
    m.load(img, [cfg])
    for lv in levels:
        m.phys_ext[0] = lv
        m.step()
    iss_got = []
    while True:
        w = m.host_pop()
        if w is None:
            break
        iss_got.append(_iss_word(w))

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(img)
    await host.run()
    for lv in levels:
        dut.uio_in.value = lv & 1
        await RisingEdge(dut.clk)
    for _ in range(PER * 4):
        dut.uio_in.value = 1
        await RisingEdge(dut.clk)

    rtl_got = []
    for _ in range(8):
        w = await _pop_rx(host)
        if w is None:
            break
        rtl_got.append(w)

    assert [w & 0xFF for w in iss_got] == payload, iss_got
    assert rtl_got == iss_got, (rtl_got, iss_got)


@cocotb.test()
async def uart_rx_framing_error(dut):
    """uart_rx.asm: stop=0 → PUSH ERR; RTL host FIFO matches ISS."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "uart_rx.asm").read_text())
    cfg = _uart_rx_cfg(float(PER))
    levels = [1] * 8 + _frame_levels(0xFF, PER, stop=0) + [1] * (PER * 16)

    m = Machine()
    m.load(img, [cfg])
    for lv in levels:
        m.phys_ext[0] = lv
        m.step()
    iss_got = []
    while True:
        w = m.host_pop()
        if w is None:
            break
        iss_got.append(_iss_word(w))

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(img)
    await host.run()
    for lv in levels:
        dut.uio_in.value = lv & 1
        await RisingEdge(dut.clk)
    for _ in range(PER * 4):
        dut.uio_in.value = 1
        await RisingEdge(dut.clk)

    rtl_got = []
    for _ in range(4):
        w = await _pop_rx(host)
        if w is None:
            break
        rtl_got.append(w)

    assert iss_got, "ISS expected ERR push"
    assert (iss_got[0] >> 8) & 3 == 2, iss_got  # PushTag.ERR
    assert rtl_got == iss_got, (rtl_got, iss_got)


@cocotb.test()
async def uart_rx_glitch_shorter_than_half_bit(dut):
    """Glitch shorter than PER/2 must not produce a host word."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "uart_rx.asm").read_text())
    cfg = _uart_rx_cfg(float(PER))
    levels = [1] * 16 + [0, 0] + [1] * (PER * 20)

    m = Machine()
    m.load(img, [cfg])
    for lv in levels:
        m.phys_ext[0] = lv
        m.step()
    assert m.host_pop() is None

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(img)
    await host.run()
    for lv in levels:
        dut.uio_in.value = lv & 1
        await RisingEdge(dut.clk)
    assert await _pop_rx(host) is None


@cocotb.test()
async def test_uart_tx_phys3(dut):
    """Check: test uart tx phys3."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    host = HostLink(dut)
    await host.reset()
    await host.load_default_cfg(
        {
            "per": 8.0,
            "msb_first": False,
            "dout_lp": 0,
            "pins": [
                {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 1},
                {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 0, "mode": PinMode.INPUT, "idle": 1},
            ],
            "events": [{"kind": EventKind.HOST_DATA}],
        },
    )
    words = assemble((ROOT / "sw" / "programs" / "uart_tx.asm").read_text())
    await host.load_program(words)
    await host.push(0x55, last=True)
    await host.run()

    pin_trace = []
    for _ in range(300):
        await RisingEdge(dut.clk)
        oe = (int(dut.uio_oe.value) >> 3) & 1
        pin = (int(dut.uio_out.value) >> 3) & 1
        pin_trace.append(pin if oe else 1)

    start = None
    for i in range(1, len(pin_trace)):
        if pin_trace[i - 1] == 1 and pin_trace[i] == 0:
            start = i
            break
    assert start is not None, "no start bit on uio[3]"
    per = 8
    bits = [pin_trace[start + k * per + per // 2] for k in range(10)]
    assert bits[0] == 0, bits
    data = sum(b << i for i, b in enumerate(bits[1:9]))
    assert data == 0x55, bits
    assert bits[9] == 1, bits
