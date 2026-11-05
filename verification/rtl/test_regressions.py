"""Directed lockstep regressions for specific bugs (descriptive names only)."""

from __future__ import annotations

from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, MissPolicy, PinMode, TickSource
from tick.cfg import dict_to_bytes
from tick.host_link import HostLink
from lib.lockstep_harness import start_run, rtl_pads
from lib.rtl_only import RTL_ONLY


# --- MFS TIME_L off-by-one after timer start ---------------------------------

_TIME_L_IMG = [
    0x4401, 0x350C, 0x4000, 0x3514, 0x4001, 0x5020, 0x5220, 0x5420, 0x5620,
    0x5820, 0x5A20, 0x5C20, 0x5E20, 0x6400, 0x0C44, 0x96C0, 0x9480, 0x0110,
    0x3034, 0x3C44, 0x6710, 0x3054, 0x6450, 0x4052, 0x7600, 0x2020, 0x5BC0,
    0x9340, 0x383C, 0x6500, 0x3954, 0x7600, 0x1600, 0x5420, 0x336C, 0x1000,
    0x8700, 0x3574, 0x4CAF, 0x309C,
]

_TIME_L_CFG = {
    "per": 4.0,
    "phase": 0,
    "msb_first": False,
    "clk_en": False,
    "cpol": False,
    "cpha": False,
    "dout_lp": 2,
    "din_lp": 3,
    "tick_source": TickSource.TIMER,
    "default_byte": 200,
    "pins": [
        {"physical": 2, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
        {"physical": 4, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": False},
        {"physical": 5, "mode": PinMode.PUSHPULL, "idle": 0, "glitch_filter": False},
        {"physical": 3, "mode": PinMode.INPUT, "idle": 0, "glitch_filter": False},
    ],
    "events": [{"kind": EventKind.HOST_DATA} for _ in range(4)],
}

_TIME_L_HOST = [0x33E, 0xA3, 0x3DF, 0x145, 0x38C, 0x2D2, 0x79, 0xB3]

_TIME_L_EXT = [
    132, 67, 78, 22, 152, 23, 197, 197, 13, 138, 189, 91, 199, 75, 192, 85,
    149, 34, 154, 95, 205, 199, 217, 209, 79, 131, 30, 68,
]

_TIME_L_N_CYC = 40


def _iss_pad_trace(img, cfg, host, ext, n_cyc, *, warmup=False):
    m = Machine()
    m.phys_ext = [(ext[0] >> p) & 1 for p in range(8)] if ext else [0] * 8
    m.load(img, [cfg])
    for hw in host:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    if warmup:
        m.phys_ext = [(ext[0] >> p) & 1 for p in range(8)]
        m.step()
    tr = []
    for cy in range(n_cyc):
        m.phys_ext = [(ext[min(cy, len(ext) - 1)] >> p) & 1 for p in range(8)]
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        tr.append((out, oe, m.ctx[0].pc))
    return tr


@cocotb.test()
async def mfs_time_l_matches_iss_after_timer_start(dut):
    """Bug: MFS TIME_L was off-by-one vs ISS after timer start; pads must match ISS."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    iss = _iss_pad_trace(
        _TIME_L_IMG, _TIME_L_CFG, _TIME_L_HOST, _TIME_L_EXT, _TIME_L_N_CYC
    )
    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, _TIME_L_CFG, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(_TIME_L_IMG)
    for hw in _TIME_L_HOST:
        await host.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = _TIME_L_EXT[0]
    await start_run(host, dut)
    rtl = []
    for cy in range(_TIME_L_N_CYC):
        dut.uio_in.value = _TIME_L_EXT[min(cy, len(_TIME_L_EXT) - 1)]
        await RisingEdge(dut.clk)
        rtl.append(rtl_pads(dut))
    for i in range(_TIME_L_N_CYC):
        io, ie, _pc = iss[i]
        ro, re = rtl[i]
        if ie != re or (io & ie) != (ro & re):
            raise AssertionError(
                f"mismatch cy={i} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
            )


# --- Trap then SETT must restart timer (PC + pads lockstep) ------------------

_SETT_IMG = [int(x, 16) for x in [
    "0x4401", "0x350c", "0x4000", "0x3514", "0x4001", "0x5020", "0x5220", "0x5420",
    "0x5620", "0x5820", "0x5a20", "0x5c20", "0x5e20", "0x5420", "0x3038", "0x100",
    "0x900", "0x7c00", "0x51a0", "0x900", "0xa1c0", "0x7800", "0x3558", "0x3b50",
    "0x5420", "0x5100", "0x2200", "0x8700", "0x44", "0x9880", "0x98c0", "0xc80",
    "0x8400", "0x7800", "0x9540", "0x57e0", "0x7c00", "0x3080", "0xe20", "0x309c",
]]

_SETT_CFG = {
    "per": 4.0, "phase": 0, "msb_first": False, "clk_en": False, "cpol": True, "cpha": False,
    "dout_lp": 1, "din_lp": 0, "clk_lp": 0, "tick_source": TickSource.TIMER,
    "default_byte": 123, "miss_policy": MissPolicy.STRETCH, "miss_vector": 28,
    "pins": [
        {"physical": 6, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": False},
        {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": True},
        {"physical": 2, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": True},
        {"physical": 5, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
    ],
    "events": [
        {"kind": EventKind.QUAL_FALL_WHILE_HIGH, "pin": 1, "qual_pin": 3, "latched": True, "trap": True, "vector": 30},
        {"kind": EventKind.QUAL_RISE_WHILE_HIGH, "pin": 3, "qual_pin": 0, "latched": False, "trap": True, "vector": 16},
        {"kind": EventKind.QUAL_FALL_WHILE_HIGH, "pin": 2, "qual_pin": 1, "latched": True, "trap": False, "vector": 6},
        {"kind": EventKind.EDGE_FALL, "pin": 0, "qual_pin": 0, "latched": False, "trap": False, "vector": 22},
    ],
}

_SETT_HOST = [0x383, 0xd0, 0x225, 0x215, 0x47, 0x22f, 0x33d, 0x317]

_SETT_EXT = [
    42, 224, 142, 184, 76, 188, 86, 70, 196, 176, 234, 248, 112, 94, 4, 238,
    156, 50, 132, 110, 40, 50, 66, 240, 182, 156, 18, 157, 84, 182, 54, 230, 64,
]


@cocotb.test(skip=RTL_ONLY)
async def trap_then_sett_restarts_timer_lockstep(dut):
    """Bug: after a trap, SETT must restart the timer; pads and PC stay lockstep with ISS."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    iss = _iss_pad_trace(
        _SETT_IMG, _SETT_CFG, _SETT_HOST, _SETT_EXT, 40, warmup=True
    )
    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, _SETT_CFG, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(_SETT_IMG)
    for hw in _SETT_HOST:
        await host.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = _SETT_EXT[0]
    await start_run(host, dut)
    core = dut.user_project.core
    pin_lead = 1
    dut.uio_in.value = _SETT_EXT[0]
    await RisingEdge(dut.clk)  # warmup
    for cy in range(40):
        dut.uio_in.value = _SETT_EXT[min(cy + pin_lead, len(_SETT_EXT) - 1)]
        await RisingEdge(dut.clk)
        io, ie, ipc = iss[cy]
        ro, re = rtl_pads(dut)
        rpc = int(core.dbg_pc.value)
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={cy} ISS=({io:#04x},{ie:#04x}) pc={ipc} RTL=({ro:#04x},{re:#04x}) pc={rpc}"
        )
        assert ipc == rpc, f"cy={cy} pc ISS={ipc} RTL={rpc}"


# --- SEND_DEFAULT + QUAL trap: pads and PC lockstep -------------------------

_SD_IMG = [int(x, 16) for x in [
    "0x3d04", "0x3e08", "0x3f0c", "0x7000", "0x3b18", "0x4000", "0x3c20", "0x4000",
    "0x7000", "0x3b2c", "0x3c30", "0x7200", "0x3e38", "0x4000", "0x3d40", "0x4001",
    "0x2200", "0x3d44", "0x2020", "0x3040", "0x3040", "0x3544", "0x3054", "0x480",
    "0xa200", "0x8d00", "0x7c00", "0x7400", "0x3c50", "0x9340", "0x56e0", "0x5420",
    "0x3344", "0x1600", "0x5aa0", "0x5420", "0x3260", "0x7600", "0x2020", "0x309c",
]]

_SD_CFG = {
    "per": 4.0, "phase": 0, "msb_first": True, "clk_en": False, "cpol": False, "cpha": True,
    "dout_lp": 1, "din_lp": 3, "clk_lp": 0, "tick_source": TickSource.TIMER,
    "default_byte": 151, "miss_policy": MissPolicy.SEND_DEFAULT, "miss_vector": 29,
    "pins": [
        {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": True},
        {"physical": 7, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": False},
        {"physical": 3, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": True},
        {"physical": 4, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": False},
    ],
    "events": [
        {"kind": EventKind.QUAL_RISE_WHILE_HIGH, "pin": 0, "qual_pin": 1, "latched": False, "trap": True, "vector": 19},
        {"kind": EventKind.EDGE_FALL, "pin": 0, "qual_pin": 3, "latched": True, "trap": False, "vector": 30},
        {"kind": EventKind.LEVEL_HIGH, "pin": 2, "qual_pin": 2, "trap": False, "vector": 18},
        {"kind": EventKind.QUAL_FALL_WHILE_HIGH, "pin": 0, "qual_pin": 0, "latched": False, "trap": False, "vector": 32},
    ],
}

_SD_HOST = [0x3cc, 0x8a]
_SD_EXT = [55, 14, 117, 41, 113, 62, 71, 19, 181, 124, 5, 191, 123, 33, 101, 127, 36, 101]


@cocotb.test(skip=RTL_ONLY)
async def send_default_qual_trap_pad_pc_lockstep(dut):
    """Bug: MISS SEND_DEFAULT with QUAL traps must keep pads and PC lockstep with ISS."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    n = 25
    iss = _iss_pad_trace(_SD_IMG, _SD_CFG, _SD_HOST, _SD_EXT, n)
    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, _SD_CFG, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(_SD_IMG)
    for hw in _SD_HOST:
        await host.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = _SD_EXT[0]
    await start_run(host, dut)
    core = dut.user_project.core
    for cy in range(n):
        dut.uio_in.value = _SD_EXT[min(cy, len(_SD_EXT) - 1)]
        await RisingEdge(dut.clk)
        io, ie, ipc = iss[cy]
        ro, re = rtl_pads(dut)
        rpc = int(core.dbg_pc.value)
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={cy} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
        )
        assert ipc == rpc, f"cy={cy} pc ISS={ipc} RTL={rpc}"
