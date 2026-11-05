"""ws2812.asm via HostLink: ISS↔RTL pads plus datasheet ns timing."""

from __future__ import annotations

from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

ROOT = Path(__file__).resolve().parents[2]

from tick import Machine, PinMode, TickSource, assemble
from tick.cfg import dict_to_bytes
from tick.host_link import HostLink
from lib.lockstep_harness import start_run, rtl_pads
from checkers.ws2812 import assert_ws2812_datasheet_ns, decode_ws2812_byte

CLK_NS = 20.0
# Fast lockstep/decode (not datasheet-real): PER=4 cycles.
PER_FAST = 4
N_CYC_FAST = 400
# Datasheet: PER ≈ 0.4 µs @ 50 MHz → 20 cycles/tick; need ≥50 µs reset low.
PER_DS = 20
N_CYC_DS = 8 * 3 * PER_DS + 2600
PAYLOAD = 0xA5


def _ws2812_cfg(per: float) -> dict:
    from tick import EventKind
    return {
        "per": per,
        "phase": 0,
        "msb_first": True,
        "tick_source": TickSource.TIMER,
        "dout_lp": 0,
        "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0}],
        "events": [{"kind": EventKind.HOST_DATA}],
    }


def _pin0_trace(pads: list[tuple[int, int]]) -> list[int]:
    """Idle-low when OE off (WS2812 line released)."""
    return [(out & 1) if (oe & 1) else 0 for out, oe in pads]


async def _run_ws2812(dut, per: int, n_cyc: int) -> tuple[list[int], list[int], Machine]:
    img = assemble((ROOT / "sw" / "programs" / "ws2812.asm").read_text())
    cfg = _ws2812_cfg(float(per))

    m = Machine()
    m.load(img, [cfg])
    m.host_push(PAYLOAD, last=True)
    iss_pads: list[tuple[int, int]] = []
    for _ in range(n_cyc):
        m.phys_ext = [0] * 8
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
    await host.push(PAYLOAD, last=True)
    dut.uio_in.value = 0
    await start_run(host, dut)
    rtl_list: list[tuple[int, int]] = []
    for _ in range(n_cyc):
        dut.uio_in.value = 0
        await RisingEdge(dut.clk)
        rtl_list.append(rtl_pads(dut))

    for i, (io, ie) in enumerate(iss_pads):
        ro, re = rtl_list[i]
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={i} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
        )
    return _pin0_trace(iss_pads), _pin0_trace(rtl_list), m


@cocotb.test()
async def ws2812_0xa5_iss_rtl_check_ws2812(dut):
    """PUSH 0xA5 LAST: pad lockstep; both sides decode as WS2812 0xA5 (tick ratios)."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    iss_tr, rtl_tr, m = await _run_ws2812(dut, PER_FAST, N_CYC_FAST)
    assert decode_ws2812_byte(iss_tr, PER_FAST) == PAYLOAD
    assert decode_ws2812_byte(rtl_tr, PER_FAST) == PAYLOAD
    assert not m.ctx[0].miss


@cocotb.test()
async def ws2812_datasheet_timing_ns(dut):
    """PER=20 @ 50 MHz: T0H/T1H/T0L/T1L and ≥50 µs reset meet datasheet ns on ISS and RTL."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    iss_tr, rtl_tr, m = await _run_ws2812(dut, PER_DS, N_CYC_DS)
    assert assert_ws2812_datasheet_ns(
        iss_tr, PER_DS, clk_ns=CLK_NS, payload=PAYLOAD
    ) == PAYLOAD
    assert assert_ws2812_datasheet_ns(
        rtl_tr, PER_DS, clk_ns=CLK_NS, payload=PAYLOAD
    ) == PAYLOAD
    assert not m.ctx[0].miss
