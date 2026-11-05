"""Engine clock via MTS ECFG and effective tick-pin selection."""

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


def _cfg(*, tick_pin: int, clk_lp: int, clk_en: bool):
    return {
        "per": 8.0,
        "tick_source": TickSource.PIN_EDGE,
        "tick_pin": tick_pin,
        "tick_on_rise": True,
        "clk_en": clk_en,
        "cpol": False,
        "cpha": False,
        "dout_lp": 0,
        "din_lp": 0,
        "clk_lp": clk_lp,
        "msb_first": True,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ],
        "events": [{"kind": EventKind.LEVEL_HIGH, "pin": 0}],
    }


@cocotb.test()
async def mts_ecfg_clk_en_ticks_from_clk_lp(dut):
    """MTS ECFG sets CLK_EN; ticks come from CLK_LP, then again from TICK.pin when cleared."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble(
        """
              LDI  r2, 0x03
              MTS  ECFG, r2
        wait: WAIT tick, stop
              LDI  r0, 0x01
              ALU  ADD r1, r0
              JMP  AL, wait
        """
    )
    # tick_pin=LP1 (phys1), clk_lp=LP2 (phys2)
    cfg = _cfg(tick_pin=1, clk_lp=2, clk_en=False)
    n = 48
    # After ECFG: only CLK_LP rises should tick. Early tick_pin rise must not count.
    ext = []
    for cy in range(n):
        v = 0
        if cy >= 8:
            v |= 1 << 1  # tick_pin high (ignored while CLK_EN)
        if cy >= 20:
            v |= 1 << 2  # CLK_LP rise → tick
        ext.append(v)

    m = Machine()
    m.load(img, [cfg])
    iss = []
    for cy in range(n):
        m.phys_ext = [(ext[cy] >> p) & 1 for p in range(8)]
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        iss.append((out, oe, m.ctx[0].regs[1]))

    assert iss[12][2] == 0, "tick_pin rise must not count before/without CLK_LP"
    assert max(r[2] for r in iss) >= 1, "CLK_LP rise must tick after ECFG"

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(img)
    dut.uio_in.value = ext[0] if ext else 0
    await start_run(host, dut)
    for cy in range(n):
        dut.uio_in.value = ext[min(cy, n - 1)]
        await RisingEdge(dut.clk)
        i = cy
        io, ie, ir1 = iss[i]
        ro, re = rtl_pads(dut)
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={i} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x}) r1={ir1}"
        )


_TRAP_SETT_IMG = [
    encode_set(True, False, 1, 1),
    encode_jmp(JmpCond.AL, 1),
    encode_set(True, False, 2, 2),
    encode_jmp(JmpCond.AL, 3),
]


def _cfg_phase(phase: int) -> dict:
    return {
        "per": 4.0,
        "phase": phase,
        "msb_first": False,
        "clk_en": False,
        "cpol": False,
        "cpha": False,
        "dout_lp": 0,
        "din_lp": 1,
        "clk_lp": 2,
        "tick_source": TickSource.TIMER,
        "default_byte": 0,
        "miss_policy": MissPolicy.TRAP,
        "miss_vector": 2,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0, "glitch_filter": False},
            {"physical": 1, "mode": PinMode.PUSHPULL, "idle": 0, "glitch_filter": False},
            {"physical": 2, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
        ],
        "events": [{"kind": EventKind.HOST_SPACE, "trap": False, "vector": 0}] * 4,
    }


async def _lockstep_phase(dut, phase: int) -> None:
    cfg = _cfg_phase(phase)
    # PHASE>0: tick0 = post+PHASE; PHASE=0: tick0 = post+PER.
    expect_delta = phase if phase > 0 else 4

    m = Machine()
    m.load(_TRAP_SETT_IMG, [cfg])
    n = 40
    iss = []
    post2 = commit2 = None
    for cy in range(n):
        m.phys_ext = [0] * 8
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        c = m.ctx[0]
        if c.miss and c.timed_active and c.timed_active.mask == 2 and post2 is None:
            post2 = cy
            assert c.timer_running, "ISS must restart timer on trap-vector SET.T"
        if post2 is not None and (out & 2) and commit2 is None:
            commit2 = cy
        iss.append((out, oe, c.pc, c.timer_running))

    assert post2 is not None, "MISS trap + SET.T never posted"
    assert commit2 is not None, "SET.T after trap never committed"
    assert commit2 - post2 == expect_delta, (
        f"ISS PHASE={phase}: commit delta {commit2 - post2} want {expect_delta}"
    )

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(_TRAP_SETT_IMG)
    dut.uio_in.value = 0
    await start_run(host, dut)
    core = dut.user_project.core
    for cy in range(n):
        dut.uio_in.value = 0
        await RisingEdge(dut.clk)
        i = cy
        io, ie, ipc, irun = iss[i]
        ro, re = rtl_pads(dut)
        rpc = int(core.dbg_pc.value)
        rrun = int(core.dbg_timer_run.value)
        assert ie == re and (io & ie) == (ro & re), (
            f"PHASE={phase} cy={i} ISS=({io:#04x},{ie:#04x}) pc={ipc} run={irun} "
            f"RTL=({ro:#04x},{re:#04x}) pc={rpc} run={rrun}"
        )
        assert ipc == rpc, f"PHASE={phase} cy={i} pc ISS={ipc} RTL={rpc}"
        # After the trap-vector SET.T posts, both sides must be running.
        if post2 is not None and i == post2:
            assert rrun == 1, (
                f"PHASE={phase} cy={i}: RTL timer still stopped after trap+SET.T "
                f"(ISS run={irun})"
            )


@cocotb.test(skip=RTL_ONLY)
async def trap_then_sett_restarts_timer_phase0(dut):
    """Check: trap then sett restarts timer phase0."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    await _lockstep_phase(dut, 0)


@cocotb.test(skip=RTL_ONLY)
async def trap_then_sett_restarts_timer_phase2(dut):
    """Check: trap then sett restarts timer phase2."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    await _lockstep_phase(dut, 2)
