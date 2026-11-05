"""MISS policies, stretch OE, and SEND_DEFAULT LSB behaviour."""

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


@cocotb.test()
async def miss_send_default_lsb_od_lockstep(dut):
    """Check: miss send default lsb od lockstep."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble("SET.T lp0=1\nhang: JMP AL, hang\n")
    cfg = {
        "per": 4.0, "msb_first": False, "dout_lp": 0, "clk_lp": 2,
        "miss_policy": MissPolicy.SEND_DEFAULT, "default_byte": 0xCB,
        "pins": [
            {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.OPENDRAIN, "idle": 1},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ],
    }
    n=40
    m=Machine(); m.load(img,[cfg])
    iss=[]
    for _ in range(n):
        m.step()
        out=oe=0
        for p in range(8):
            if m.phys_oe[p]:
                oe|=1<<p; out|=(m.phys_drive[p]&1)<<p
        iss.append((out,oe))
    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0,cfg,enable_mask=None))
    await host.cfg_write_map({0x00:0x01})
    await host.load_program(img)
    dut.uio_in.value = 0xFF
    await start_run(host, dut)
    rtl=[]
    for cy in range(n):
        dut.uio_in.value=0xFF
        await RisingEdge(dut.clk)
        rtl.append((int(dut.uio_out.value)&0xFF, int(dut.uio_oe.value)&0xFF))
    for i in range(n):
        io,ie=iss[i]; ro,re=rtl[i]
        assert ie==re and (io&ie)==(ro&re), f"cy={i} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"


async def _lockstep(dut, img, cfg, n_cyc, ext, host=None):
    host_words = host or []
    m = Machine()
    m.load(img, [cfg])
    for hw in host_words:
        m.host_push(hw & 0xFF)
    iss = []
    for cy in range(n_cyc):
        m.phys_ext = [(ext[cy] >> p) & 1 for p in range(8)]
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        iss.append((out, oe, m.ctx[0].pc, m.ctx[0].evf, m.ctx[0].ev_pending, m.ctx[0].miss))

    hl = HostLink(dut)
    await hl.reset()
    await hl.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await hl.cfg_write_map({0x00: 0x01})
    await hl.load_program(img)
    for hw in host_words:
        await hl.push(hw & 0xFF)
    dut.uio_in.value = ext[0] if ext else 0
    await start_run(hl, dut)
    for cy in range(n_cyc):
        dut.uio_in.value = ext[min(cy, len(ext) - 1)]
        await RisingEdge(dut.clk)
        i = cy
        i_out, i_oe, *_ = iss[i]
        r_out = int(dut.uio_out.value) & 0xFF
        r_oe = int(dut.uio_oe.value) & 0xFF
        assert i_oe == r_oe and (i_out & i_oe) == (r_out & r_oe), (
            f"cy={i} ISS=({i_out:#04x},{i_oe:#04x}) RTL=({r_out:#04x},{r_oe:#04x})"
        )
    return iss


@cocotb.test()
async def miss_stretch_holds_only_clock_pin(dut):
    """MISS stretch OD-drives only CLK_LP low ."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble("SET.T lp0=1\nhang: JMP AL, hang\n")
    cfg = {
        "per": 4.0,
        "clk_lp": 2,
        "dout_lp": 0,
        "miss_policy": MissPolicy.STRETCH,
        "pins": [
            {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.OPENDRAIN, "idle": 1},
            {"physical": 3, "mode": PinMode.OPENDRAIN, "idle": 1},
        ],
    }
    ext = [0xFF] * 30
    await _lockstep(dut, img, cfg, 24, ext)


@cocotb.test()
async def miss_flag_send_default_trap_policies(dut):
    """MISS flag / send-default / trap policies match ISS pins ."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble("SET.T lp0=1\nhang: JMP AL, hang\ntrapv: JMP AL, trapv\n")
    for pol in (MissPolicy.FLAG, MissPolicy.SEND_DEFAULT, MissPolicy.TRAP):
        cfg = {
            "per": 4.0,
            "dout_lp": 0,
            "miss_policy": pol,
            "miss_vector": 2,
            "default_byte": 0xA5,
            "msb_first": True,
            "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}],
        }
        ext = [0xFF] * 40
        await _lockstep(dut, img, cfg, 32, ext)


IMG__trap_clears_stretch_oe_on_clk_lp = [int(x, 16) for x in [
    "0x3f04", "0x40ff", "0x6060", "0x4408", "0x3510", "0x3f1c", "0x4000",
    "0x6010", "0x4404", "0x3524", "0x9000", "0x9440", "0x3030",
]]


CFG__trap_clears_stretch_oe_on_clk_lp = {
    "per": 16.0,
    "phase": 0,
    "msb_first": False,
    "clk_en": False,
    "cpol": True,
    "cpha": False,
    "dout_lp": 0,
    "din_lp": 3,
    "clk_lp": 0,
    "tick_source": TickSource.TIMER,
    "default_byte": 11,
    "miss_policy": MissPolicy.STRETCH,
    "miss_vector": 5,
    "pins": [
        {"physical": 4, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": True},
        {"physical": 5, "mode": PinMode.PUSHPULL, "idle": 0, "glitch_filter": True},
        {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0, "glitch_filter": False},
        {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": True},
    ],
    "events": [
        {"kind": EventKind.LEVEL_LOW, "pin": 3, "qual_pin": 2, "trap": False, "vector": 1},
        {"kind": EventKind.HOST_SPACE, "pin": 0, "qual_pin": 1, "trap": False, "vector": 7},
        {"kind": EventKind.EDGE_FALL, "pin": 0, "qual_pin": 0, "latched": False, "trap": False, "vector": 5},
        {"kind": EventKind.EDGE_FALL, "pin": 1, "qual_pin": 2, "latched": True, "trap": True, "vector": 12},
    ],
}


HOST__trap_clears_stretch_oe_on_clk_lp = [int(x, 16) for x in ["0x3d3", "0xc8", "0x267", "0xf1", "0x350", "0xa2", "0x30a", "0x20a"]]


EXT__trap_clears_stretch_oe_on_clk_lp = [
    207, 166, 160, 7, 0, 44, 42, 169, 201, 70, 238, 165, 131, 168, 194, 163, 103, 0, 3,
    236, 35, 207, 192, 32, 137, 231, 44, 139, 226, 202, 129, 163, 64, 7, 3, 9, 97, 101,
    233, 197, 103, 38, 104, 3, 169, 175, 107, 228, 139, 44, 109, 105, 36, 7, 198, 111,
    238, 236, 102, 197, 134, 136, 14, 96, 47, 239, 15, 239, 98, 68,
]


@cocotb.test(skip=RTL_ONLY)
async def trap_clears_stretch_oe_on_clk_lp(dut):
    """Check: trap clears stretch oe on clk lp."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    n = 80
    m = Machine()
    m.load(IMG__trap_clears_stretch_oe_on_clk_lp, [CFG__trap_clears_stretch_oe_on_clk_lp])
    for hw in HOST__trap_clears_stretch_oe_on_clk_lp:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    iss = []
    for cy in range(n):
        m.phys_ext = [(EXT__trap_clears_stretch_oe_on_clk_lp[min(cy, len(EXT__trap_clears_stretch_oe_on_clk_lp) - 1)] >> p) & 1 for p in range(8)]
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        iss.append((out, oe, m.ctx[0].pc, m.ctx[0].stretching, m.ctx[0].evf))

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__trap_clears_stretch_oe_on_clk_lp, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__trap_clears_stretch_oe_on_clk_lp)
    for hw in HOST__trap_clears_stretch_oe_on_clk_lp:
        await host.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = EXT__trap_clears_stretch_oe_on_clk_lp[0] if EXT__trap_clears_stretch_oe_on_clk_lp else 0
    await start_run(host, dut)
    core = dut.user_project.core
    bad = None
    for cy in range(n):
        dut.uio_in.value = EXT__trap_clears_stretch_oe_on_clk_lp[min(cy, len(EXT__trap_clears_stretch_oe_on_clk_lp) - 1)]
        await RisingEdge(dut.clk)
        i = cy
        io, ie, ipc, ist, ievf = iss[i]
        ro, re = rtl_pads(dut)
        rpc = int(core.dbg_pc.value)
        rst = int(core.u_queue.stretching_obs.value) if hasattr(core.u_queue, "stretching_obs") else -1
        if ie != re or (io & ie) != (ro & re):
            bad = (i, io, ie, ro, re, ipc, rpc, ist, rst, ievf)
            dut._log.info(
                f"MISMATCH cy={i} ISS=({io:#x},{ie:#x}) pc={ipc} st={ist} evf={ievf:#x} "
                f"RTL=({ro:#x},{re:#x}) pc={rpc} st={rst}"
            )
            break
        if i <= 12 or i == 66:
            live = int(core.ev_live.value) & 0xF
            pend = int(core.ev_pending.value) & 0xF
            trap = int(core.u_events.trap_req.value) if hasattr(core, "event_trap_req") else -1
            lp = int(core.lp_in.value) & 0xF
            dut._log.info(
                f"cy={i} ISS=({io:#x},{ie:#x}) pc={ipc} st={ist} "
                f"RTL=({ro:#x},{re:#x}) pc={rpc} st={rst} "
                f"lp={lp:x} live={live:x} pend={pend:x} trap={trap}"
            )
    assert bad is None, bad
