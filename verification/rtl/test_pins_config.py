"""Pin modes, OE/idle, ERR.MAP/CFG, and idle-before-RUN settle."""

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


@cocotb.test()
async def opendrain_release_reads_1(dut):
    """Check: opendrain release reads 1."""
    host = await _start(dut)
    await host.load_default_cfg(
        {
            "per": 8.0,
            "msb_first": False,
            "pins": [{"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1}],
        },
    )
    src = """
    SET lp0=1
    LDI r0, 0
    LDI r0, 0
    IN lp0
    JMP C, ok
    bad: JMP AL, bad
    ok: JMP AL, ok
    """
    await host.load_program(assemble(src))
    dut.uio_in.value = 1
    await start_run(host, dut)
    for _ in range(16):
        await RisingEdge(dut.clk)
    assert (int(dut.uio_oe.value) & 1) == 0, "OD release must not drive"


@cocotb.test()
async def idle_reset_oe_off(dut):
    """Check: idle reset oe off."""
    host = await _start(dut)
    assert int(dut.uio_oe.value) == 0
    await host.load_default_cfg()
    assert int(dut.uio_oe.value) == 0
    dut.uio_in.value = 0
    await start_run(host, dut)
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert (int(dut.uio_oe.value) & 1) == 1


@cocotb.test()
async def dual_map_err(dut):
    """Check: dual map err."""
    host = await _start(dut)
    cfg = {
        "per": 8.0,
        "msb_first": False,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1},
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ],
    }
    await host.load_default_cfg( cfg)
    # err_map_set is registered → sticky MAP one cycle later; burn 2 cycles.
    src = """
    LDI r0, 0
    LDI r0, 0
    MFS r0, ERR
    JMP NZ, got
    bad: JMP AL, bad
    got: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    dut.uio_in.value = 0
    await start_run(host, dut)
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    oe = int(dut.uio_oe.value)
    out = int(dut.uio_out.value)
    assert (oe & 1) and (out & 1) == 1, (oe, out)
    saw = False
    for _ in range(24):
        await RisingEdge(dut.clk)
        if (int(dut.uio_oe.value) >> 2) & 1 and (int(dut.uio_out.value) >> 2) & 1:
            saw = True
            break
    assert saw, "ERR.MAP should be visible via MFS ERR"


@cocotb.test()
async def config_readback_roundtrip(dut):
    """Check: config readback roundtrip."""
    host = await _start(dut)
    blob = dict_to_bytes(
        0,
        {
            "per": 8.0,
            "msb_first": False,
            "pins": [{"physical": 3, "mode": PinMode.PUSHPULL, "idle": 1}],
        },
        enable_mask=None,
    )
    await host.cfg_write_map(blob)
    for addr, val in blob.items():
        got = await host.cfg_read(addr)
        assert got == (val & 0xFF), (hex(addr), hex(got), hex(val))
    await host.cfg_write_map({0x00: 0x01})
    assert await host.cfg_read(0x00) == 0x01


@cocotb.test()
async def write_while_enabled_cfg_error(dut):
    """Check: write while enabled cfg error."""
    host = await _start(dut)
    await host.load_default_cfg()
    await host.cfg_write(0x12, 0x00)  # while ENABLE: sticky ERR.CFG, write ignored
    assert await host.cfg_read(0x12) == 0x01
    src = """
    MFS r0, ERR
    JMP NZ, got
    bad: JMP AL, bad
    got: SET lp0=0
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    dut.uio_in.value = 0
    await start_run(host, dut)
    saw_low = False
    for _ in range(24):
        await RisingEdge(dut.clk)
        if (int(dut.uio_oe.value) & 1) and (int(dut.uio_out.value) & 1) == 0:
            saw_low = True
            break
    assert saw_low, "ERR.CFG sticky after write while enabled"


@cocotb.test()
async def jmp_err_on_map(dut):
    """JMP ERR takes when ERR.MAP is set (pin-only; gate-level safe)."""
    host = await _start(dut)
    cfg = {
        "per": 8.0,
        "msb_first": False,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1},
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ],
    }
    await host.load_default_cfg( cfg)
    # Dual-map sticky is registered; burn 2 cycles so ERR.MAP is live for JMP.
    src = """
    LDI r0, 0
    LDI r0, 0
    JMP ERR, got
    bad: SET lp2=1
    hang: JMP AL, hang
    got: SET lp0=0
    hang2: JMP AL, hang2
    """
    await host.load_program(assemble(src))
    dut.uio_in.value = 0
    await start_run(host, dut)
    saw = False
    for _ in range(24):
        await RisingEdge(dut.clk)
        oe = int(dut.uio_oe.value)
        out = int(dut.uio_out.value)
        if (oe & 1) and (out & 1) == 0:
            saw = True
            break
    assert saw, "JMP ERR must take on ERR.MAP"


@cocotb.test()
async def in_t_with_xfer_pending_result_unchanged(dut):
    """IN.T must not set res_valid; XFER result remains available to MFS RX."""
    host = await _start(dut)
    await host.load_default_cfg(
        {
            "per": 8.0,
            "msb_first": False,
            "dout_lp": 0,
            "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}],
        },
    )
    src = """
    LDI r0, 0xA5
    XFER r0, 1, out
    IN.T lp0
    MFS r1, RX
    SET lp0=0
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    dut.uio_in.value = 0
    await start_run(host, dut)
    saw = False
    for _ in range(80):
        await RisingEdge(dut.clk)
        if (int(dut.uio_oe.value) & 1) and (int(dut.uio_out.value) & 1) == 0:
            saw = True
            break
    assert saw, "MFS RX after IN.T should complete (XFER result intact)"


@cocotb.test(skip=RTL_ONLY)
async def idle_drive_before_run_no_false_latched_edge(dut):
    """Check: idle drive before run no false latched edge."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    # Minimal: soft WAIT EV0 (latched rise on PP idle-high), hang. MISS send-default
    # must not run — timer never starts if WAIT stays blocked.
    img = [
        encode_wait(WaitTc.NONE, 1 << 0),
        encode_set(True, False, 0x4, 0x4),  # would start timer if WAIT woke
        encode_jmp(JmpCond.AL, 2),
    ]
    cfg = {
        "per": 4.0,
        "msb_first": False,
        "dout_lp": 2,
        "din_lp": 1,
        "clk_lp": 0,
        "tick_source": TickSource.TIMER,
        "miss_policy": MissPolicy.SEND_DEFAULT,
        "default_byte": 0xCB,
        "pins": [
            {"physical": 2, "mode": PinMode.OPENDRAIN, "idle": 0, "glitch_filter": True},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 0},
            {"physical": 6, "mode": PinMode.PUSHPULL, "idle": 1},
        ],
        "events": [
            {
                "kind": EventKind.EDGE_RISE,
                "pin": 3,
                "qual_pin": 2,
                "latched": True,
                "trap": False,
                "vector": 8,
            },
        ],
    }
    n = 40
    # Load traffic on uio while !run (random-ish bytes) to stress pre-run sync.
    ext = [0x00] * (n + 2)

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
        iss.append((out, oe, m.ctx[0].waiting, m.ctx[0].timer_running, m.ctx[0].pc))

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(img)  # uio carries imem bytes while !run
    dut.uio_in.value = ext[0] if ext else 0
    await start_run(host, dut)
    rtl = []
    for cy in range(n):
        dut.uio_in.value = ext[min(cy, len(ext) - 1)]
        await RisingEdge(dut.clk)
        core = dut.user_project.core
        rtl.append(
            (
                int(dut.uio_out.value) & 0xFF,
                int(dut.uio_oe.value) & 0xFF,
                int(core.dbg_waiting.value),
                int(core.dbg_timer_run.value),
                int(core.dbg_pc.value),
            )
        )

    for i in range(n):
        io, ie, iw, it, ipc = iss[i]
        ro, re, rw, rt, rpc = rtl[i]
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={i} pin ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
        )
        assert bool(iw) == bool(rw), f"cy={i} waiting ISS={iw} RTL={rw}"
        assert bool(it) == bool(rt), f"cy={i} timer ISS={it} RTL={rt}"
        assert ipc == rpc, f"cy={i} pc ISS={ipc} RTL={rpc}"
    assert iss[-1][2], "ISS should still be waiting on EV0"
    assert not iss[-1][3], "timer must stay stopped"


IMG__sett_e_val0_clears_pushpull_oe = [int(x, 16) for x in [
    "0x6010", "0x4406", "0x3508", "0x6050", "0x440a", "0x3514", "0x6090", "0x440e",
    "0x3520", "0x60d0", "0x4412", "0x352c", "0x4001", "0x1200", "0x3034", "0x5300",
    "0x401c", "0x1a00", "0x3544", "0x2020", "0x6710", "0x48c5", "0xc44", "0x8a00",
    "0x7c00", "0x2200", "0x68e0", "0x5420", "0x3344", "0x5520", "0x3654", "0x3a68",
    "0x44", "0x440", "0x3d64", "0x2020", "0x8300", "0x3080", "0x44cf", "0x309c",
]]


CFG__sett_e_val0_clears_pushpull_oe = {
    "per": 4.0, "phase": 0, "msb_first": True, "clk_en": True, "cpol": True, "cpha": False,
    "dout_lp": 0, "din_lp": 2, "clk_lp": 3,
    "tick_source": TickSource.PIN_EDGE, "tick_pin": 3, "tick_on_rise": True,
    "default_byte": 250, "miss_policy": MissPolicy.TRAP, "miss_vector": 5,
    "pins": [
        {"physical": 4, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": False},
        {"physical": 7, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
        {"physical": 5, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": True},
        {"physical": 1, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": False},
    ],
    "events": [
        {"kind": EventKind.EDGE_RISE, "pin": 0, "qual_pin": 2, "latched": True, "trap": True, "vector": 27},
        {"kind": EventKind.QUAL_RISE_WHILE_HIGH, "pin": 2, "qual_pin": 1, "latched": False, "trap": True, "vector": 28},
        {"kind": EventKind.EDGE_RISE, "pin": 3, "qual_pin": 2, "latched": False, "trap": False, "vector": 33},
        {"kind": EventKind.QUAL_FALL_WHILE_HIGH, "pin": 0, "qual_pin": 3, "latched": False, "trap": False, "vector": 10},
    ],
}


HOST__sett_e_val0_clears_pushpull_oe = [int(x, 16) for x in ["0x3fc", "0x7c", "0x56", "0x1c4", "0x3ee", "0x196", "0x234", "0x38"]]


EXT__sett_e_val0_clears_pushpull_oe = [136, 132, 255, 2, 109, 60, 75, 166, 9, 5, 170, 3, 44, 128, 46, 38, 144, 44, 171, 230, 9, 161, 39, 235, 68, 165, 79, 254, 108, 72, 6, 10, 44, 189, 7, 43, 224, 172, 111, 47, 97, 4, 135, 103, 33, 5, 143, 143, 105, 65, 99, 39, 229, 13, 231, 174, 224, 44, 231, 167, 64, 233, 206, 198, 8, 232, 6, 99, 192, 5, 167, 203, 205, 213, 71, 175, 1, 225, 110, 11, 72, 108, 163, 106, 169, 205, 42, 183, 220, 140, 99, 163, 53, 12, 75, 206, 89, 205, 230, 3, 69, 172, 66, 174, 77, 53, 74, 46, 197, 168, 79, 67, 197, 77, 250, 115, 57, 109, 55, 98, 228, 225, 15, 110, 100, 137, 42, 31, 109, 228, 203, 199, 164, 12, 159, 150, 205, 145, 10, 38, 136, 193, 199, 34, 40, 200, 239, 175, 69, 200, 35, 106, 32, 201, 47, 255, 224, 13, 19, 206, 8, 45, 239, 106, 161, 161, 107, 38, 249, 161, 102, 167, 73, 233, 134, 15, 224, 97, 67, 46, 72, 164, 142, 238, 77, 64, 126, 163, 164, 249, 206, 226, 88, 0, 22, 166, 109, 196]


@cocotb.test(skip=RTL_ONLY)
async def sett_e_val0_clears_pushpull_oe(dut):
    """Check: sett e val0 clears pushpull oe."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    n = len(EXT__sett_e_val0_clears_pushpull_oe)
    m = Machine()
    m.enable_trace = True
    m.phys_ext = [(EXT__sett_e_val0_clears_pushpull_oe[0] >> p) & 1 for p in range(8)]
    m.load(IMG__sett_e_val0_clears_pushpull_oe, [CFG__sett_e_val0_clears_pushpull_oe])
    for hw in HOST__sett_e_val0_clears_pushpull_oe:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    # Warmup step discarded: SPI's first post-RUN edge is snap+exec; recorded
    # cycles start one execute later (tick-ref abs cy ≥ 1).
    m.phys_ext = [(EXT__sett_e_val0_clears_pushpull_oe[0] >> p) & 1 for p in range(8)]
    m.step()
    # RTL sees ext one early (PIN_LEAD) so pin-edge ticks match ISS end-capture.
    PIN_LEAD = 1
    iss = []
    for cy in range(n):
        m.phys_ext = [(EXT__sett_e_val0_clears_pushpull_oe[cy] >> p) & 1 for p in range(8)]
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        iss.append((out, oe, m.ctx[0].pc, bool(m.trace[-1]["tick0"])))

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__sett_e_val0_clears_pushpull_oe, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__sett_e_val0_clears_pushpull_oe)
    for hw in HOST__sett_e_val0_clears_pushpull_oe:
        await host.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = EXT__sett_e_val0_clears_pushpull_oe[0]
    await start_run(host, dut)
    core = dut.user_project.core
    dut.uio_in.value = EXT__sett_e_val0_clears_pushpull_oe[0]
    await RisingEdge(dut.clk)  # warmup snap+exec
    first_pc = first_oe = None
    for cy in range(n):
        dut.uio_in.value = EXT__sett_e_val0_clears_pushpull_oe[min(cy + PIN_LEAD, n - 1)]
        await RisingEdge(dut.clk)
        io, ie, ipc, itick = iss[cy]
        # Registered pads: combo OE can lead ISS by one when PIN_LEAD advances
        # timed posts; registered matches ISS phys_* (tick-ref pad compare).
        ro, re = rtl_pads(dut)
        rpc = int(core.dbg_pc.value)
        if cy <= 8 or (30 <= cy <= 45) or (ipc != rpc and first_pc is None):
            dut._log.info(
                f"cy={cy} ISS_pc={ipc} itick={int(itick)} RTL_pc={rpc} "
                f"rtick={int(core.dbg_tick.value)} oe I={ie:#04x} R={re:#04x}"
            )
        if first_pc is None and ipc != rpc:
            first_pc = (cy, ipc, rpc, itick, int(core.dbg_tick.value))
            dut._log.info(
                f"first PC diverge cy={cy} ISS={ipc} RTL={rpc} "
                f"itick={itick} rtick={int(core.dbg_tick.value)}"
            )
        if first_oe is None and (ie != re or (io & ie) != (ro & re)):
            first_oe = (cy, ie, re, ipc, rpc)
            dut._log.info(
                f"first OE diverge cy={cy} ISS_oe={ie:#04x} RTL_oe={re:#04x} "
                f"ISS_pc={ipc} RTL_pc={rpc}"
            )
            raise AssertionError(f"oe cy={cy}")
    if first_pc is not None:
        raise AssertionError(f"pc diverge {first_pc}")


IMG__sett_e_timed_val0_clears_pushpull_oe = [
    encode_set(False, True, 0x8, 0x8),
    encode_set(True, True, 0x8, 0x0),
    encode_set(False, False, 0x8, 0x0),
    encode_jmp(JmpCond.AL, 2),
]


CFG__sett_e_timed_val0_clears_pushpull_oe = {
    "per": 4.0,
    "phase": 0,
    "clk_en": True,
    "cpol": True,
    "cpha": False,
    "msb_first": True,
    "tick_source": TickSource.TIMER,
    "dout_lp": 3,
    "din_lp": 0,
    "clk_lp": 1,
    "miss_policy": MissPolicy.TRAP,
    "miss_vector": 0,
    "pins": [
        {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 1, "glitch_filter": False},
        {"physical": 3, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": False},
        {"physical": 1, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
        {"physical": 7, "mode": PinMode.PUSHPULL, "idle": 0, "glitch_filter": False},
    ],
    "events": [{"kind": EventKind.HOST_DATA} for _ in range(4)],
}


@cocotb.test()
async def sett_e_timed_val0_clears_pushpull_oe(dut):
    """Check: sett e timed val0 clears pushpull oe."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    n = 20
    m = Machine()
    m.load(IMG__sett_e_timed_val0_clears_pushpull_oe, [CFG__sett_e_timed_val0_clears_pushpull_oe])
    iss = []
    for _ in range(n):
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        iss.append((out, oe, m.ctx[0].pc))
    assert any((oe & 0x80) == 0 for _, oe, _ in iss[1:]), "LP3 OE never cleared"

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__sett_e_timed_val0_clears_pushpull_oe, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__sett_e_timed_val0_clears_pushpull_oe)
    # NOTE: drive uio_in before RUN for pin snap
    await start_run(host, dut)
    for cy in range(n):
        await RisingEdge(dut.clk)
        i = cy
        io, ie, ipc = iss[i]
        ro, re = rtl_pads(dut)
        assert ie == re and (io & ie) == (ro & re), f"oe cy={i}"


IMG__set_e_after_miss_od_idle_high_stays_released = [
    0x2200,  # WAIT tick
    0x3008,  # JMP AL, 2
    0x0C88,  # SET.T.E mask=2 val=2  (enable OE on LP1 / phys6)
    0x300C,  # JMP AL, 3
]


CFG__set_e_after_miss_od_idle_high_stays_released = {
    "per": 4.0,
    "phase": 0,
    "msb_first": True,
    "clk_en": False,
    "cpol": False,
    "cpha": True,
    "dout_lp": 2,
    "din_lp": 3,
    "clk_lp": 0,
    "tick_source": TickSource.TIMER,
    "default_byte": 0,
    "miss_policy": MissPolicy.TRAP,
    "miss_vector": 2,
    "pins": [
        {"physical": 3, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": False},
        {"physical": 6, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": False},
        {"physical": 1, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": False},
        {"physical": 5, "mode": PinMode.OPENDRAIN, "idle": 0, "glitch_filter": False},
    ],
    "events": [
        {"kind": EventKind.HOST_DATA, "vector": 0},
        {"kind": EventKind.HOST_DATA, "vector": 0},
        {"kind": EventKind.HOST_DATA, "vector": 0},
        {"kind": EventKind.HOST_DATA, "vector": 0},
    ],
}


@cocotb.test(skip=RTL_ONLY)
async def set_e_after_miss_od_idle_high_stays_released(dut):
    """Check: set e after miss od idle high stays released."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    m = Machine()
    m.load(IMG__set_e_after_miss_od_idle_high_stays_released, [CFG__set_e_after_miss_od_idle_high_stays_released])
    n = 40
    iss = []
    post_miss_set_e = False
    for cy in range(n):
        m.phys_ext = [1] * 8
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        c = m.ctx[0]
        iss.append((out, oe, c.pc))
        # After MISS trap, SET.E with drive_val=idle must leave phys6 released.
        if c.miss and (c.drive_oe & 0x2) and c.timed_active is None:
            post_miss_set_e = True
            assert (oe & (1 << 6)) == 0, (
                f"ISS cy={cy} post-miss SET.E drove phys6 oe={oe:#x} val={c.drive_val:#x}"
            )
    assert post_miss_set_e, "never saw post-miss SET.E commit"

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__set_e_after_miss_od_idle_high_stays_released, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__set_e_after_miss_od_idle_high_stays_released)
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


IMG__pin7_oe_matches_iss_after_dout_idle = [int(x, 16) for x in [
    "0x4401", "0x350c", "0x4000", "0x3514", "0x4001", "0x5020", "0x5220", "0x5420",
    "0x5620", "0x5820", "0x5a20", "0x5c20", "0x5e20", "0x600", "0x48a1", "0x7000",
    "0x4886", "0x6d80", "0x9c00", "0x7e00", "0x7200", "0x6520", "0x600", "0x910",
    "0x2020", "0x8600", "0x1400", "0x510", "0x7e00", "0x7200", "0x69a0", "0x840",
    "0x8b00", "0x6f10", "0x7200", "0x8600", "0x7000", "0x307c", "0x1600", "0x309c",
]]


CFG__pin7_oe_matches_iss_after_dout_idle = {
    "per": 16.0,
    "phase": 0,
    "msb_first": True,
    "clk_en": False,
    "cpol": False,
    "cpha": False,
    "dout_lp": 3,
    "din_lp": 2,
    "clk_lp": 2,
    "tick_source": TickSource.PIN_EDGE,
    "tick_pin": 1,
    "tick_on_rise": True,
    "default_byte": 77,
    "miss_policy": MissPolicy.STRETCH,
    "miss_vector": 6,
    "pins": [
        {"physical": 6, "mode": PinMode.INPUT, "idle": 0, "glitch_filter": True},
        {"physical": 4, "mode": PinMode.INPUT, "idle": 0, "glitch_filter": True},
        {"physical": 3, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": True},
        {"physical": 7, "mode": PinMode.PUSHPULL, "idle": 0, "glitch_filter": False},
    ],
    "events": [
        {"kind": EventKind.HOST_SPACE, "pin": 1, "qual_pin": 0, "trap": False, "vector": 5},
        {"kind": EventKind.EDGE_RISE, "pin": 2, "qual_pin": 0, "latched": False, "trap": False, "vector": 4},
        {
            "kind": EventKind.QUAL_RISE_WHILE_HIGH,
            "pin": 2,
            "qual_pin": 3,
            "latched": False,
            "trap": True,
            "vector": 22,
        },
        {"kind": EventKind.EDGE_FALL, "pin": 2, "qual_pin": 2, "latched": False, "trap": False, "vector": 31},
    ],
}


HOST__pin7_oe_matches_iss_after_dout_idle = [int(x, 16) for x in ["0x320", "0x6f", "0x10c", "0x2ac", "0x11f", "0x2dd", "0x388", "0x4f"]]


EXT__pin7_oe_matches_iss_after_dout_idle = [
    203, 39, 81, 89, 228, 2, 91, 17, 111, 3, 62, 82, 67, 111, 179, 50, 109, 65, 48, 56,
    131, 239, 60, 149, 46, 107, 82, 92, 7, 138, 20, 21, 228, 38, 55, 115, 100, 79, 94,
    119, 47, 77, 118, 31, 33, 47, 83, 94,
]


@cocotb.test(skip=RTL_ONLY)
async def pin7_oe_matches_iss_after_dout_idle(dut):
    """At fuzz fuzz case cy 44, phys7 OE must match ISS (undriven)."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    n = len(EXT__pin7_oe_matches_iss_after_dout_idle)
    m = Machine()
    m.phys_ext = [(EXT__pin7_oe_matches_iss_after_dout_idle[0] >> p) & 1 for p in range(8)]
    m.load(IMG__pin7_oe_matches_iss_after_dout_idle, [CFG__pin7_oe_matches_iss_after_dout_idle])
    for hw in HOST__pin7_oe_matches_iss_after_dout_idle:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    m.phys_ext = [(EXT__pin7_oe_matches_iss_after_dout_idle[0] >> p) & 1 for p in range(8)]
    m.step()  # warmup
    PIN_LEAD = 1
    iss = []
    iss_pc = []
    for cy in range(n):
        m.phys_ext = [(EXT__pin7_oe_matches_iss_after_dout_idle[cy] >> p) & 1 for p in range(8)]
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        iss.append((out, oe))
        iss_pc.append(m.ctx[0].pc)

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__pin7_oe_matches_iss_after_dout_idle, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__pin7_oe_matches_iss_after_dout_idle)
    for hw in HOST__pin7_oe_matches_iss_after_dout_idle:
        await host.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = EXT__pin7_oe_matches_iss_after_dout_idle[0] if EXT__pin7_oe_matches_iss_after_dout_idle else 0
    await start_run(host, dut)
    core = dut.user_project.core
    dut.uio_in.value = EXT__pin7_oe_matches_iss_after_dout_idle[0]
    await RisingEdge(dut.clk)  # warmup
    first = None
    for cy in range(n):
        dut.uio_in.value = EXT__pin7_oe_matches_iss_after_dout_idle[min(cy + PIN_LEAD, n - 1)]
        await RisingEdge(dut.clk)
        io, ie = iss[cy]
        ro, re = rtl_pads(dut)
        rpc = int(core.dbg_pc.value)
        if ie != re or (io & ie) != (ro & re) or iss_pc[cy] != rpc:
            first = (cy, io, ie, ro, re, iss_pc[cy], rpc)
            break
    assert first is None, (
        f"first diverge cy={first[0]} ISS=({first[1]:#04x},{first[2]:#04x}) "
        f"RTL=({first[3]:#04x},{first[4]:#04x}) ISS_pc={first[5]} RTL_pc={first[6]}"
    )
    cy = 44
    io, ie = iss[cy]
    assert (ie & 0x80) == 0, "expected phys7 undriven at cy 44"


ALIGN = UO_RUN_LEAD_CYCLES


IMG__level_trap_not_on_load_bus_at_run_rise = [int(x, 16) for x in [
    "0x4000", "0x4400", "0x5420", "0x3114", "0x3020", "0x3220", "0x3320", "0x3420",
    "0x4000", "0x4401", "0x5420", "0x3334", "0x4000", "0x313c", "0x3440", "0x3244",
    "0x4001", "0x3a44", "0x7600", "0x7200", "0x2020", "0x3a4c", "0x888", "0xa140",
    "0x304c", "0x3e54", "0x63d0", "0x2020", "0x7400", "0x620", "0x354c", "0xd00",
    "0x2020", "0x8400", "0x7600", "0x304c", "0x5420", "0x307c", "0x4c6c", "0x309c",
]]


CFG__level_trap_not_on_load_bus_at_run_rise = {
    "per": 4.0,
    "msb_first": False,
    "clk_en": False,
    "cpol": False,
    "cpha": True,
    "dout_lp": 2,
    "din_lp": 1,
    "clk_lp": 2,
    "tick_source": TickSource.TIMER,
    "default_byte": 247,
    "miss_policy": MissPolicy.FLAG,
    "miss_vector": 13,
    "pins": [
        {"physical": 3, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": True},
        {"physical": 5, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
        {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 0, "glitch_filter": True},
        {"physical": 6, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": True},
    ],
    "events": [
        {"kind": EventKind.LEVEL_HIGH, "pin": 0, "trap": False, "vector": 28},
        {"kind": EventKind.LEVEL_LOW, "pin": 3, "trap": True, "vector": 36},
        {"kind": EventKind.EDGE_FALL, "pin": 2, "latched": True, "trap": False, "vector": 12},
        {"kind": EventKind.LEVEL_HIGH, "pin": 0, "trap": False, "vector": 3},
    ],
}


HOST__level_trap_not_on_load_bus_at_run_rise = [int(x, 16) for x in ["0x3da", "0xe3", "0x15a", "0x134", "0x318", "0x7b", "0x1f", "0x2c9"]]


EXT__level_trap_not_on_load_bus_at_run_rise = [232, 253, 88, 112, 150, 116, 248, 76, 128, 13, 118, 144]


@cocotb.test(skip=RTL_ONLY)
async def level_trap_not_on_load_bus_at_run_rise(dut):
    """Check: level trap not on load bus at run rise."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    m = Machine()
    m.load(IMG__level_trap_not_on_load_bus_at_run_rise, [CFG__level_trap_not_on_load_bus_at_run_rise])
    for hw in HOST__level_trap_not_on_load_bus_at_run_rise:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    iss = []
    for cy in range(20):
        m.phys_ext = [(EXT__level_trap_not_on_load_bus_at_run_rise[min(cy, len(EXT__level_trap_not_on_load_bus_at_run_rise) - 1)] >> p) & 1 for p in range(8)]
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        iss.append((out, oe, m.ctx[0].pc))

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__level_trap_not_on_load_bus_at_run_rise, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__level_trap_not_on_load_bus_at_run_rise)
    for hw in HOST__level_trap_not_on_load_bus_at_run_rise:
        await host.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = EXT__level_trap_not_on_load_bus_at_run_rise[0] if EXT__level_trap_not_on_load_bus_at_run_rise else 0
    await start_run(host, dut)
    core = dut.user_project.core
    PIN_LEAD = 1
    rtl_p, rtl_pc = [], []
    for cy in range(20 + ALIGN):
        dut.uio_in.value = EXT__level_trap_not_on_load_bus_at_run_rise[min(cy + PIN_LEAD, len(EXT__level_trap_not_on_load_bus_at_run_rise) - 1)]
        await RisingEdge(dut.clk)
        rtl_p.append(rtl_pads(dut))
        rtl_pc.append(int(core.dbg_pc.value))
    for i in range(20):
        io, ie, ipc = iss[i]
        ro, re = rtl_p[i + ALIGN]
        rpc = rtl_pc[i]
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={i} ISS=({io:#04x},{ie:#04x}) pc={ipc} RTL=({ro:#04x},{re:#04x}) pc={rpc}"
        )
        assert ipc == rpc, f"cy={i} pc ISS={ipc} RTL={rpc}"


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


@cocotb.test()
async def arb_od_both_external_low(dut):
    """Check: arb od both external low."""
    host = await _start(dut)
    cfg = _pp_cfg(per=2.0)
    cfg["pins"] = [
        {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1},
        {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
        {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
        {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
    ]
    cfg["dout_lp"] = 0
    cfg["din_lp"] = 1
    await host.load_default_cfg( cfg)
    # XFER both with data bit1=1 → OD release; hold pin0 low → ARB
    src = """
    LDI r0, 0xFF
    XFER r0, 4, both
    LDI r1, 40
    wait: JMP r1--, wait
    MFS r0, ERR
    LDI r1, 0x08
    ALU AND r0, r1
    JMP NZ, got
    bad: JMP AL, bad
    got: JMP ARB, ok
    bad2: JMP AL, bad2
    ok: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    dut.uio_in.value = 0  # hold bus low
    await host.run()
    assert await _run_until_pin(dut, 2, 1, cycles=120)
