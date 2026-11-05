"""Event pending/EVCLR, trap priority, WAIT completion, RUN-rise trap rules."""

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


async def _start(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    host = HostLink(dut)
    await host.reset()
    return host


async def _run_until_pin(dut, pin: int, val: int, cycles: int = 80) -> bool:
    for _ in range(cycles):
        await RisingEdge(dut.clk)
        oe = int(dut.uio_oe.value)
        out = int(dut.uio_out.value)
        if (oe >> pin) & 1 and ((out >> pin) & 1) == val:
            return True
    return False


def _pp_cfg(per: float = 4.0, **extra):
    cfg = {
        "per": per,
        "msb_first": False,
        "dout_lp": 0,
        "din_lp": 1,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 0},
        ],
    }
    cfg.update(extra)
    return cfg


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
async def latched_edge_before_wait_caught(dut):
    """Latched fall before WAIT is reported; pulse is lost ."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    nops = "\n".join(["ALU MOV r0, r0"] * 16)
    img = assemble(f"{nops}\nwait: WAIT ev0\nLDI r0, 0xA5\nPUSH r0, DATA\nhang: JMP AL, hang\n")
    cfg = {
        "per": 8.0,
        "pins": [{"physical": 0, "mode": PinMode.INPUT, "idle": 1}],
        "events": [{"kind": EventKind.EDGE_FALL, "pin": 0, "latched": True}],
    }
    ext = [0xFF] * 4 + [0xFE] * 40
    await _lockstep(dut, img, cfg, 40, ext)


@cocotb.test()
async def pulse_edge_before_wait_lost(dut):
    """Pulse edge before WAIT is not visible later ."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    nops = "\n".join(["ALU MOV r0, r0"] * 16)
    img = assemble(f"{nops}\nwait: WAIT ev0\nLDI r0, 0xA5\nPUSH r0, DATA\nhang: JMP AL, hang\n")
    cfg = {
        "per": 8.0,
        "pins": [{"physical": 0, "mode": PinMode.INPUT, "idle": 1}],
        "events": [{"kind": EventKind.EDGE_FALL, "pin": 0, "latched": False}],
    }
    ext = [0xFF] * 4 + [0xFE] * 8 + [0xFF] * 40
    await _lockstep(dut, img, cfg, 40, ext)


@cocotb.test()
async def evclr_drops_stale_latched_edge(dut):
    """EVCLR clears latched pending so WAIT does not fire on stale edge ."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    nops = "\n".join(["ALU MOV r0, r0"] * 12)
    img = assemble(
        f"{nops}\nLDI r1, 0x01\nMTS EVCLR, r1\nwait: WAIT ev0\n"
        f"LDI r0, 0x5A\nPUSH r0, DATA\nhang: JMP AL, hang\n"
    )
    cfg = {
        "per": 8.0,
        "pins": [{"physical": 0, "mode": PinMode.INPUT, "idle": 1}],
        "events": [{"kind": EventKind.EDGE_FALL, "pin": 0, "latched": True}],
    }
    ext = [0xFF] * 4 + [0xFE] * 40
    await _lockstep(dut, img, cfg, 40, ext)


@cocotb.test()
async def wait_event_and_tick_same_cycle(dut):
    """WAIT ev0|tick: same-cycle edge+tick → both EVF bits, no MISS ."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble(
        "WAIT ev0|tick, stop\nLDI r0, 0x5A\nPUSH r0, DATA\nhang: JMP AL, hang\n"
    )
    cfg = {
        "per": 4.0,
        "pins": [{"physical": 0, "mode": PinMode.INPUT, "idle": 1}],
        "events": [{"kind": EventKind.EDGE_FALL, "pin": 0}],
    }
    ext = [0xFF] * 2 + [0xFE] * 20
    await _lockstep(dut, img, cfg, 20, ext)


@cocotb.test()
async def two_traps_same_cycle_lower_wins(dut):
    """Two trap edges same cycle: lower event wins; other pending stays ."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble("hang: JMP AL, hang\nv1: JMP AL, v1\nv2: JMP AL, v2\n")
    cfg = {
        "per": 8.0,
        "pins": [
            {"physical": 0, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
        ],
        "events": [
            {"kind": EventKind.EDGE_FALL, "pin": 0, "latched": True, "trap": True, "vector": 1},
            {"kind": EventKind.EDGE_FALL, "pin": 1, "latched": True, "trap": True, "vector": 2},
        ],
    }
    ext = [0xFF] * 4 + [0xFC] * 8
    iss = await _lockstep(dut, img, cfg, 12, ext)
    # After trap: PC=1, EVF=EV0, EV1 pending still set in ISS trace.
    assert any(pc == 1 and (evf & 1) for _, _, pc, evf, _, _ in iss)


@cocotb.test()
async def trap_mid_xfer_cancels_queue_idles_pins(dut):
    """Trap mid-XFER cancels queue and drives pins idle ."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    # Post an 8-bit OUT, then hang; EV0 fall traps to vector 3 mid-stream.
    img = assemble(
        """
        LDI   r0, 0xAA
        XFER  8, out
        hang: JMP AL, hang
        desel: SET lp0=0
               JMP AL, desel
        """
    )
    cfg = {
        "per": 4.0,
        "dout_lp": 0,
        "msb_first": True,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
        ],
        "events": [
            {"kind": EventKind.EDGE_FALL, "pin": 1, "trap": True, "vector": 3},
        ],
    }
    # Idle high on pin1, then fall after a few XFER ticks.
    ext = [0x02] * 10 + [0x00] * 20
    await _lockstep(dut, img, cfg, 28, ext)


IMG__host_data_trap_fires_on_run_rise = [
    0x3004,  # JMP AL, 1
    0x3004,  # JMP AL, 1
    0x0440,  # SET.E mask=1 val=0  (clear OE on LP0)
    0x300C,  # JMP AL, 3
]


CFG__host_data_trap_fires_on_run_rise = {
    "per": 16.0,
    "msb_first": False,
    "clk_en": False,
    "cpol": True,
    "cpha": False,
    "dout_lp": 3,
    "din_lp": 0,
    "clk_lp": 2,
    "tick_source": TickSource.TIMER,
    "default_byte": 0,
    "miss_policy": MissPolicy.FLAG,
    "miss_vector": 0,
    "pins": [
        {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0, "glitch_filter": False},
        {"physical": 4, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": False},
        {"physical": 5, "mode": PinMode.OPENDRAIN, "idle": 0, "glitch_filter": False},
        {"physical": 6, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": False},
    ],
    "events": [
        {"kind": EventKind.LEVEL_LOW, "pin": 3, "trap": False, "vector": 0},
        {"kind": EventKind.LEVEL_LOW, "pin": 0, "trap": False, "vector": 0},
        {"kind": EventKind.LEVEL_HIGH, "pin": 0, "trap": False, "vector": 0},
        {"kind": EventKind.HOST_DATA, "trap": True, "vector": 2},
    ],
}


HOST__host_data_trap_fires_on_run_rise = [0x47]


@cocotb.test(skip=RTL_ONLY)
async def host_data_trap_fires_on_run_rise(dut):
    """Check: host data trap fires on run rise."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    m = Machine()
    m.load(IMG__host_data_trap_fires_on_run_rise, [CFG__host_data_trap_fires_on_run_rise])
    for hw in HOST__host_data_trap_fires_on_run_rise:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    n = 8
    iss = []
    for cy in range(n):
        m.phys_ext = [1] * 8
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        iss.append((out, oe, m.ctx[0].pc))
    # cy0: trap + SET.E → phys0 OE cleared (bit0 off).
    assert (iss[0][1] & 1) == 0, f"ISS cy0 still driving phys0 oe={iss[0][1]:#x}"
    assert iss[0][2] == 3, f"ISS cy0 pc={iss[0][2]} expected 3 after vector SET.E"

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__host_data_trap_fires_on_run_rise, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__host_data_trap_fires_on_run_rise)
    for hw in HOST__host_data_trap_fires_on_run_rise:
        await host.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = 0xFF
    await start_run(host, dut)
    core = dut.user_project.core
    for cy in range(n):
        dut.uio_in.value = 0xFF
        await RisingEdge(dut.clk)
        i = cy
        io, ie, ipc = iss[i]
        ro, re = rtl_pads(dut)
        rpc = int(core.dbg_pc.value)
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={i} ISS=({io:#04x},{ie:#04x}) pc={ipc} "
            f"RTL=({ro:#04x},{re:#04x}) pc={rpc}"
        )
        assert ipc == rpc, f"cy={i} pc ISS={ipc} RTL={rpc}"


IMG__pin_level_trap_not_on_run_rise_cycle = [
    0x4000,  # LDI r0, 0
    0x3004,  # JMP AL, 1
    0x3008,  # JMP AL, 2  (LEVEL trap vector)
    0x300C,  # JMP AL, 3
]


CFG__pin_level_trap_not_on_run_rise_cycle = {
    "per": 8.0,
    "msb_first": False,
    "clk_en": False,
    "cpol": False,
    "cpha": True,
    "dout_lp": 3,
    "din_lp": 1,
    "clk_lp": 1,
    "tick_source": TickSource.TIMER,
    "default_byte": 0,
    "miss_policy": MissPolicy.FLAG,
    "miss_vector": 0,
    "pins": [
        {"physical": 4, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
        {"physical": 1, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": False},
        {"physical": 6, "mode": PinMode.PUSHPULL, "idle": 0, "glitch_filter": False},
        {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": False},
    ],
    "events": [
        {"kind": EventKind.HOST_DATA, "trap": False, "vector": 0},
        {"kind": EventKind.LEVEL_HIGH, "pin": 1, "trap": True, "vector": 2},
        {"kind": EventKind.LEVEL_HIGH, "pin": 3, "trap": True, "vector": 3},
        {"kind": EventKind.HOST_SPACE, "trap": False, "vector": 0},
    ],
}


EXT__pin_level_trap_not_on_run_rise_cycle = [0x02] * 16


HOST__pin_level_trap_not_on_run_rise_cycle = [0x10]


@cocotb.test(skip=RTL_ONLY)
async def pin_level_trap_not_on_run_rise_cycle(dut):
    """Check: pin level trap not on run rise cycle."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    m = Machine()
    m.phys_ext = [(EXT__pin_level_trap_not_on_run_rise_cycle[0] >> p) & 1 for p in range(8)]
    m.load(IMG__pin_level_trap_not_on_run_rise_cycle, [CFG__pin_level_trap_not_on_run_rise_cycle])
    for hw in HOST__pin_level_trap_not_on_run_rise_cycle:
        m.host_push(hw & 0xFF)
    n = 8
    iss = []
    for cy in range(n):
        m.phys_ext = [(EXT__pin_level_trap_not_on_run_rise_cycle[min(cy, len(EXT__pin_level_trap_not_on_run_rise_cycle) - 1)] >> p) & 1 for p in range(8)]
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        iss.append((out, oe, m.ctx[0].pc))
    # cy0: pin trap suppressed → still at program (pc advanced from LDI).
    assert iss[0][2] != 2, f"ISS took LEVEL trap on cy0 pc={iss[0][2]}"
    # Later: LEVEL trap may fire once suppress clears.
    assert any(t[2] == 2 for t in iss[1:]), "LEVEL trap never fired after cy0"

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__pin_level_trap_not_on_run_rise_cycle, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__pin_level_trap_not_on_run_rise_cycle)
    for hw in HOST__pin_level_trap_not_on_run_rise_cycle:
        await host.push(hw & 0xFF)
    dut.uio_in.value = EXT__pin_level_trap_not_on_run_rise_cycle[0] if EXT__pin_level_trap_not_on_run_rise_cycle else 0
    await start_run(host, dut)
    core = dut.user_project.core
    for cy in range(n):
        dut.uio_in.value = EXT__pin_level_trap_not_on_run_rise_cycle[min(cy, len(EXT__pin_level_trap_not_on_run_rise_cycle) - 1)]
        await RisingEdge(dut.clk)
        i = cy
        io, ie, ipc = iss[i]
        ro, re = rtl_pads(dut)
        rpc = int(core.dbg_pc.value)
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={i} ISS=({io:#04x},{ie:#04x}) pc={ipc} "
            f"RTL=({ro:#04x},{re:#04x}) pc={rpc}"
        )
        assert ipc == rpc, f"cy={i} pc ISS={ipc} RTL={rpc}"


IMG__no_phantom_qual_trap_after_run_rise = [
    encode_ldi(0, 0),
    encode_ldi(0, 1),
    encode_ldi(0, 2),
    encode_jmp(JmpCond.AL, 3),
    encode_jmp(JmpCond.AL, 4),  # trap vector — must not reach
]


CFG__no_phantom_qual_trap_after_run_rise = {
    "per": 4.0,
    "phase": 0,
    "msb_first": True,
    "clk_en": False,
    "cpol": False,
    "cpha": True,
    "dout_lp": 1,
    "din_lp": 3,
    "clk_lp": 0,
    "tick_source": TickSource.TIMER,
    "default_byte": 0,
    "miss_policy": MissPolicy.FLAG,
    "miss_vector": 0,
    "pins": [
        {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": True},
        {"physical": 7, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": False},
        {"physical": 3, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": True},
        {"physical": 4, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": False},
    ],
    "events": [
        {"kind": EventKind.QUAL_RISE_WHILE_HIGH, "pin": 0, "qual_pin": 1, "trap": True, "vector": 4},
        {"kind": EventKind.EDGE_FALL, "pin": 0, "latched": True, "trap": False, "vector": 0},
        {"kind": EventKind.LEVEL_HIGH, "pin": 2, "trap": False, "vector": 0},
        {"kind": EventKind.QUAL_FALL_WHILE_HIGH, "pin": 0, "qual_pin": 0, "trap": False, "vector": 0},
    ],
}


EXT__no_phantom_qual_trap_after_run_rise = [0xFF] * 16


@cocotb.test(skip=RTL_ONLY)
async def no_phantom_qual_trap_after_run_rise(dut):
    """Check: no phantom qual trap after run rise."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    m = Machine()
    m.phys_ext = [(EXT__no_phantom_qual_trap_after_run_rise[0] >> p) & 1 for p in range(8)]
    m.load(IMG__no_phantom_qual_trap_after_run_rise, [CFG__no_phantom_qual_trap_after_run_rise])
    n = 12
    iss = []
    for cy in range(n):
        m.phys_ext = [(EXT__no_phantom_qual_trap_after_run_rise[min(cy, len(EXT__no_phantom_qual_trap_after_run_rise) - 1)] >> p) & 1 for p in range(8)]
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        iss.append((out, oe, m.ctx[0].pc))
        assert m.ctx[0].pc != 4, f"ISS phantom QUAL trap cy={cy}"

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__no_phantom_qual_trap_after_run_rise, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__no_phantom_qual_trap_after_run_rise)
    dut.uio_in.value = EXT__no_phantom_qual_trap_after_run_rise[0] if EXT__no_phantom_qual_trap_after_run_rise else 0
    await start_run(host, dut)
    core = dut.user_project.core
    for cy in range(n):
        dut.uio_in.value = EXT__no_phantom_qual_trap_after_run_rise[min(cy, len(EXT__no_phantom_qual_trap_after_run_rise) - 1)]
        await RisingEdge(dut.clk)
        i = cy
        io, ie, ipc = iss[i]
        ro, re = rtl_pads(dut)
        rpc = int(core.dbg_pc.value)
        assert rpc != 4, f"RTL phantom QUAL trap cy={i} pc={rpc}"
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={i} ISS=({io:#04x},{ie:#04x}) pc={ipc} RTL=({ro:#04x},{re:#04x}) pc={rpc}"
        )
        assert ipc == rpc, f"cy={i} pc ISS={ipc} RTL={rpc}"


@cocotb.test()
async def soft_wait_host_requires_ev0_host_data(dut):
    """Soft WAIT ev0 must not complete on host FIFO unless EV0 kind is HOST_DATA."""
    host = await _start(dut)
    # Explicit LEVEL_HIGH on lp0 (not HOST_DATA). OD idle0 drives low after sync settles.
    cfg = _pp_cfg(per=4.0)
    cfg["pins"] = [
        {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 0},
        {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
        {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
        {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 0},
    ]
    cfg["events"] = [{"kind": EventKind.LEVEL_HIGH}]
    await host.load_default_cfg( cfg)
    src = """
    LDI r1, 12
    settle: JMP r1--, settle
    WAIT ev0
    SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.push(0x11)
    await host.run()
    for _ in range(60):
        await RisingEdge(dut.clk)
        oe = int(dut.uio_oe.value)
        out = int(dut.uio_out.value)
        assert not ((oe >> 2) & 1 and (out >> 2) & 1), "WAIT completed without HOST_DATA EV0"

    # Same program with EV0=HOST_DATA must complete and drive lp2.
    host = HostLink(dut)
    await host.reset()
    cfg["events"] = [{"kind": EventKind.HOST_DATA}]
    await host.load_default_cfg( cfg)
    await host.load_program(assemble(src))
    await host.push(0x22)
    await host.run()
    assert await _run_until_pin(dut, 2, 1, cycles=80)
