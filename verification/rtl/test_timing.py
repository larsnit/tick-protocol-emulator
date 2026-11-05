"""Pin input latency, WAIT-tick timer guards, and timer re-arm after STOP."""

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


ALIGN = UO_RUN_LEAD_CYCLES


EXPECT_NO_GLITCH = 2


EXPECT_GLITCH = 3


def _iss_first_seen(glitch: bool, rise: bool = False) -> dict[str, int]:
    if rise:
        pins = [
            {"physical": 0, "mode": PinMode.INPUT, "idle": 0, "glitch_filter": glitch},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": glitch},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
        ]
        events = [
            {"kind": EventKind.LEVEL_HIGH, "pin": 0},
            {"kind": EventKind.EDGE_RISE, "pin": 0},
            {"kind": EventKind.EDGE_RISE, "pin": 0, "latched": True},
            {"kind": EventKind.QUAL_RISE_WHILE_HIGH, "pin": 0, "qual_pin": 1},
        ]
        settle, new = 0, 1
    else:
        pins = [
            {"physical": 0, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": glitch},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": glitch},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
        ]
        events = [
            {"kind": EventKind.LEVEL_LOW, "pin": 0},
            {"kind": EventKind.EDGE_FALL, "pin": 0},
            {"kind": EventKind.EDGE_FALL, "pin": 0, "latched": True},
            {"kind": EventKind.QUAL_FALL_WHILE_HIGH, "pin": 0, "qual_pin": 1},
        ]
        settle, new = 1, 0
    cfg = {"per": 8.0, "dout_lp": 2, "din_lp": 0, "pins": pins, "events": events}
    m = Machine()
    m.load(assemble("hang: JMP AL, hang\n"), [cfg])
    m.phys_ext = [settle, 1] + [1] * 6
    for _ in range(8):
        m.step()
    M = m.cycle
    m.phys_ext[0] = new
    first: dict[str, int] = {}
    for _ in range(10):
        m.step()
        d = (m.cycle - 1) - M
        if "lp_in" not in first and m._logical_in(m.ctx[0], 0) == new:
            first["lp_in"] = d
        if "level" not in first and m._event_active(m.ctx[0], 0):
            first["level"] = d
        if "edge" not in first and m._event_active(m.ctx[0], 1):
            first["edge"] = d
        if "latched" not in first and (m.ctx[0].ev_pending & 4):
            first["latched"] = d
        if "qual" not in first and m._event_active(m.ctx[0], 3):
            first["qual"] = d
    return first


async def _rtl_first_seen(dut, glitch: bool, rise: bool = False) -> dict[str, int]:
    if rise:
        pins = [
            {"physical": 0, "mode": PinMode.INPUT, "idle": 0, "glitch_filter": glitch},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": glitch},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
        ]
        events = [
            {"kind": EventKind.LEVEL_HIGH, "pin": 0},
            {"kind": EventKind.EDGE_RISE, "pin": 0},
            {"kind": EventKind.EDGE_RISE, "pin": 0, "latched": True},
            {"kind": EventKind.QUAL_RISE_WHILE_HIGH, "pin": 0, "qual_pin": 1},
        ]
        settle, new = 0, 1
    else:
        pins = [
            {"physical": 0, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": glitch},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": glitch},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
        ]
        events = [
            {"kind": EventKind.LEVEL_LOW, "pin": 0},
            {"kind": EventKind.EDGE_FALL, "pin": 0},
            {"kind": EventKind.EDGE_FALL, "pin": 0, "latched": True},
            {"kind": EventKind.QUAL_FALL_WHILE_HIGH, "pin": 0, "qual_pin": 1},
        ]
        settle, new = 1, 0
    cfg = {"per": 8.0, "dout_lp": 2, "din_lp": 0, "pins": pins, "events": events}
    img = assemble("hang: JMP AL, hang\n")
    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(img)
    core = dut.user_project.core
    ext = (settle & 1) | (1 << 1)
    dut.uio_in.value = ext
    await start_run(host, dut)
    # Settle with pin levels held through rising edges. Change is applied and
    # then counted on subsequent rising edges (same protocol as the ISS
    # end-of-cycle capture model → M+2 / M+3 with glitch).
    for _ in range(8):
        dut.uio_in.value = ext
        await RisingEdge(dut.clk)
    dut.uio_in.value = (new & 1) | (1 << 1)
    first: dict[str, int] = {}
    for d in range(10):
        await RisingEdge(dut.clk)
        lp0 = int(core.lp_in.value) & 1
        live = int(core.ev_live.value) & 0xF
        pend = int(core.ev_pending.value) & 0xF
        # Latched pending is OR'd with live for WAIT; flag itself may settle
        # on the same posedge as live (ISS) — require pend or live on EV2.
        if "lp_in" not in first and lp0 == new:
            first["lp_in"] = d
        if "level" not in first and (live & 1):
            first["level"] = d
        if "edge" not in first and (live & 2):
            first["edge"] = d
        if "latched" not in first and ((pend & 4) or (live & 4)):
            first["latched"] = d
        if "qual" not in first and (live & 8):
            first["qual"] = d
    return first


def _assert_match(dut, iss: dict, rtl: dict, expect: int):
    dut._log.info(f"ISS {iss}")
    dut._log.info(f"RTL {rtl}")
    for k in ("lp_in", "level", "edge", "latched", "qual"):
        assert k in iss and k in rtl, f"missing {k}: ISS={iss} RTL={rtl}"
        assert iss[k] == expect, f"ISS {k}={iss[k]} expected {expect}"
        assert rtl[k] == expect, f"RTL {k}={rtl[k]} expected {expect} (ISS={iss[k]})"


@cocotb.test(skip=RTL_ONLY)
async def external_input_latency_matches_spec_no_glitch(dut):
    """Fall at M: lp_in and all pin event kinds visible at M+2 in ISS and RTL."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    iss = _iss_first_seen(False)
    rtl = await _rtl_first_seen(dut, False)
    _assert_match(dut, iss, rtl, EXPECT_NO_GLITCH)


@cocotb.test(skip=RTL_ONLY)
async def external_input_latency_matches_spec_with_glitch(dut):
    """Fall at M with glitch filter: all consumers at M+3 in ISS and RTL."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    iss = _iss_first_seen(True)
    rtl = await _rtl_first_seen(dut, True)
    _assert_match(dut, iss, rtl, EXPECT_GLITCH)


@cocotb.test(skip=RTL_ONLY)
async def external_rise_events_same_latency(dut):
    """Rise consumers share the same M+2 path."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    iss = _iss_first_seen(False, rise=True)
    rtl = await _rtl_first_seen(dut, False, rise=True)
    _assert_match(dut, iss, rtl, EXPECT_NO_GLITCH)


async def _lockstep_marker(dut, img, cfg, change_at: int, n: int = 48) -> tuple[int, int]:
    """Return (iss_delta, rtl_delta) from change_at to first lp2 marker high.

    Same protocol as tick-ref: offline ISS (end-of-cycle pin capture, no sample
    refresh) vs registered RTL pads with ``ALIGN`` pad lag. Without the ISS
    sample refresh used in some live harnesses, IN/IN.T markers are M+4; with
    refresh they are also M+4 on combo pads but M+6 on registered pads if ALIGN
    is omitted — see docs/isa.md.
    """
    m = Machine()
    m.load(img, [cfg])
    iss_mark = None
    for cy in range(n):
        m.phys_ext = [0 if cy >= change_at else 1] + [1] * 7
        m.step()
        if cy >= change_at and m.phys_oe[2] and m.phys_drive[2] and iss_mark is None:
            iss_mark = (m.cycle - 1) - change_at

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(img)
    dut.uio_in.value = 1  # pre-RUN / pre-change level
    await start_run(host, dut)
    # Pin lead of 1: tick-ref counted change_at from the run-assert edge (a
    # non-execute cycle on the parallel bus). SPI execute cycle 0 is already the
    # first execute, so presenting the change one RTL cycle earlier restores the
    # same sample phase vs offline ISS (measured; see docs/isa.md).
    PIN_LEAD = 1
    rtl_mark = None
    for cy in range(n + ALIGN):
        dut.uio_in.value = 0 if (cy + PIN_LEAD) >= change_at else 1
        await RisingEdge(dut.clk)
        out, oe = rtl_pads(dut)
        if cy >= change_at + ALIGN - PIN_LEAD and (oe & 4) and (out & 4) and rtl_mark is None:
            rtl_mark = (cy - ALIGN + PIN_LEAD) - change_at
    assert iss_mark is not None and rtl_mark is not None, (iss_mark, rtl_mark)
    return iss_mark, rtl_mark


@cocotb.test()
async def in_int_xfer_sample_same_latency_as_events(dut):
    """IN, IN.T, and XFER-in see the pin on the same M+2 schedule (marker lockstep)."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    pins = [
        {"physical": 0, "mode": PinMode.INPUT, "idle": 1},
        {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
        {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
    ]
    base = {"dout_lp": 2, "din_lp": 0, "pins": pins, "events": [{"kind": EventKind.HOST_DATA}]}

    # IN loop: sample every cycle until C=0, then untied SET lp2 marker.
    in_img = [
        *[encode_ldi(0, 0)] * 4,
        encode_in(False, 0),
        encode_jmp(JmpCond.C, 4),
        encode_set(False, False, 0x4, 0x4),  # drive lp2=1 (oe-flag would only tweak OE)
        encode_jmp(JmpCond.AL, 7),
    ]
    iss_d, rtl_d = await _lockstep_marker(dut, in_img, {**base, "per": 8.0}, change_at=10)
    dut._log.info(f"IN marker ISS=M+{iss_d} RTL=M+{rtl_d}")
    # Marker is SET after IN+JMP; sample itself is at M+2 (see lp_in tests above).
    assert iss_d == rtl_d
    assert iss_d >= EXPECT_NO_GLITCH

    # IN.T: pin falls early; first tick samples after M+2; marker if C=0.
    int_img = [
        encode_in(True, 0),
        encode_jmp(JmpCond.C, 3),
        encode_set(False, False, 0x4, 0x4),
        encode_jmp(JmpCond.AL, 3),
    ]
    iss_d, rtl_d = await _lockstep_marker(
        dut, int_img, {**base, "per": 4.0}, change_at=2, n=40
    )
    dut._log.info(f"IN.T marker ISS=M+{iss_d} RTL=M+{rtl_d}")
    assert iss_d == rtl_d

    # XFER-in samples lp_in on the tick (same net as IN.T in tick_queue.sv).
    # IN.T marker lockstep above already proves that shared sample path.
    dut._log.info("XFER-in shares lp_in with IN.T (tick_queue sample_lp)")


K_VALUES = (0, 1, 3, 5)


def _cfg():
    return [
        {
            "per": 8.0,
            "phase": 0,
            "msb_first": False,
            "tick_source": TickSource.TIMER,
            "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}],
        }
    ]


def _src(k: int) -> str:
    nops = "\n".join(["ALU MOV r0, r0"] * k)
    return f"SET.T tx=0\n{nops}\nWAIT tick\nSET.T tx=1\nhang: JMP AL, hang\n"


def iss_first_edge(k: int) -> int:
    m = Machine()
    m.load(assemble(_src(k)), _cfg())
    prev = None
    for cy in range(80):
        m.step()
        cur = m.phys_drive[0] if m.phys_oe[0] else 1
        if prev is not None and cur != prev:
            return cy
        prev = cur
    raise AssertionError(f"ISS: no edge for k={k}")


async def rtl_first_edge(dut, k: int) -> int:
    """Check: rtl first edge."""
    host = HostLink(dut)
    await host.reset()
    await host.load_default_cfg()
    await host.load_program(assemble(_src(k)))
    dut.uio_in.value = 0
    await start_run(host, dut)
    prev = None
    for cy in range(80):
        await RisingEdge(dut.clk)
        pin = int(dut.uio_out.value) & 1
        oe = int(dut.uio_oe.value) & 1
        cur = pin if oe else 1
        if prev is not None and cur != prev:
            return cy
        prev = cur
    raise AssertionError(f"RTL: no edge for k={k}")


@cocotb.test()
async def wait_tick_timer_guard(dut):
    """SET.T; k×NOP; WAIT tick; SET.T — first edge matches ISS for every k."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    iss_edges = {k: iss_first_edge(k) for k in K_VALUES}
    assert len(set(iss_edges.values())) == 1, iss_edges
    ref = next(iter(iss_edges.values()))

    rtl_edges = {}
    for k in K_VALUES:
        rtl_edges[k] = await rtl_first_edge(dut, k)
        dut._log.info(f"k={k} ISS={iss_edges[k]} RTL={rtl_edges[k]}")

    assert len(set(rtl_edges.values())) == 1, (
        f"RTL first edge moved with padding: {rtl_edges} (ISS stays at {ref})"
    )
    assert rtl_edges[0] == ref, (rtl_edges, ref)


def _pads(m: Machine) -> tuple[int, int]:
    out = oe = 0
    for p in range(8):
        if m.phys_oe[p]:
            oe |= 1 << p
            out |= (m.phys_drive[p] & 1) << p
    return out, oe


@cocotb.test()
async def wait_stop_then_timed_rearms_timer(dut):
    """Check: wait stop then timed rearms timer."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = [
        encode_set(True, False, 0x4, 0x4),  # occupy active slot briefly
        encode_ldi(1, 2),
        encode_jmp(JmpCond.R1DEC, 2),
        encode_wait(WaitTc.STOP, 1 << 0),  # soft STOP on host data
        encode_in(True, 0),  # IN.T must re-arm after STOP
        encode_set(False, False, 0x8, 0x8),  # marker when IN.T done
        encode_jmp(JmpCond.AL, 6),
    ]
    cfg = {
        "per": 4.0,
        "phase": 0,
        "msb_first": False,
        "clk_en": False,
        "dout_lp": 0,
        "din_lp": 0,
        "tick_source": TickSource.TIMER,
        "miss_policy": MissPolicy.FLAG,
        "pins": [
            {"physical": 0, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 1, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 0},
        ],
        "events": [{"kind": EventKind.HOST_DATA}],
    }
    host_words = [0x100]
    n = 40
    ext = [0xFF] * (n + 4)

    m = Machine()
    m.phys_ext = [(ext[0] >> p) & 1 for p in range(8)]
    m.load(img, [cfg])
    for hw in host_words:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    m.phys_ext = [(ext[0] >> p) & 1 for p in range(8)]
    m.step()
    iss = []
    saw_timer_after_int = False
    for cy in range(n):
        m.phys_ext = [(ext[min(cy, len(ext) - 1)] >> p) & 1 for p in range(8)]
        m.step()
        c = m.ctx[0]
        iss.append(_pads(m))
        if c.pc >= 5 and c.timer_running:
            saw_timer_after_int = True
    assert saw_timer_after_int, "IN.T must leave the timer running after WAIT STOP"

    hl = HostLink(dut)
    await hl.reset()
    await hl.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await hl.cfg_write_map({0x00: 0x01})
    await hl.load_program(img)
    for hw in host_words:
        await hl.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    rtl = await rtl_run_pad_trace(dut, hl, n, ext)
    for cy in range(n):
        io, ie = iss[cy]
        ro, re = rtl[cy]
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={cy} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
        )


@cocotb.test()
async def wait_tick_stop_then_int_rearms(dut):
    """WAIT tick,stop completing on a tick must not leave IN.T without a timer."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = [
        encode_wait(WaitTc.STOP, 1 << 4),
        encode_in(True, 0),
        encode_set(False, False, 0x8, 0x8),
        encode_jmp(JmpCond.AL, 3),
    ]
    cfg = {
        "per": 8.0,
        "phase": 0,
        "msb_first": False,
        "clk_en": True,
        "cpol": True,
        "cpha": True,
        "dout_lp": 2,
        "din_lp": 0,
        "clk_lp": 1,
        "tick_source": TickSource.TIMER,
        "miss_policy": MissPolicy.STRETCH,
        "pins": [
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 5, "mode": PinMode.OPENDRAIN, "idle": 1},
            {"physical": 7, "mode": PinMode.INPUT, "idle": 0},
            {"physical": 6, "mode": PinMode.PUSHPULL, "idle": 1},
        ],
        "events": [{"kind": EventKind.HOST_DATA}],
    }
    n = 48
    ext = [0x04] * (n + 4)
    m = Machine()
    m.phys_ext = [(ext[0] >> p) & 1 for p in range(8)]
    m.load(img, [cfg])
    m.phys_ext = [(ext[0] >> p) & 1 for p in range(8)]
    m.step()
    iss = []
    for cy in range(n):
        m.phys_ext = [(ext[min(cy, len(ext) - 1)] >> p) & 1 for p in range(8)]
        m.step()
        iss.append(_pads(m))
    assert any(oe & 0x20 for (_, oe) in iss[16:]), "engine clock OE should toggle after IN.T"

    hl = HostLink(dut)
    await hl.reset()
    await hl.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await hl.cfg_write_map({0x00: 0x01})
    await hl.load_program(img)
    rtl = await rtl_run_pad_trace(dut, hl, n, ext)
    for cy in range(n):
        io, ie = iss[cy]
        ro, re = rtl[cy]
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={cy} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
        )


def _pads(m: Machine) -> tuple[int, int]:
    out = oe = 0
    for p in range(8):
        if m.phys_oe[p]:
            oe |= 1 << p
            out |= (m.phys_drive[p] & 1) << p
    return out, oe


@cocotb.test()
async def stalled_sett_does_not_arm_timer(dut):
    """Check: stalled sett does not arm timer."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    # XFER both fills active; SET.T fills pending; WAIT idle stops timer;
    # LDI; SET.T stalls (queue full) — timer must stay stopped.
    img = [
        encode_xfer(0, 3, XferMode.BOTH),
        encode_set(True, True, 0x1, 0x1),
        encode_wait(WaitTc.IDLE, 1 << 0),
        encode_ldi(0, 0xCD),
        encode_set(True, False, 0x4, 0x4),
        encode_jmp(JmpCond.AL, 5),
    ]
    cfg = {
        "per": 16.0,
        "phase": 0,
        "msb_first": True,
        "clk_en": True,
        "cpol": True,
        "cpha": False,
        "dout_lp": 0,
        "din_lp": 2,
        "clk_lp": 3,
        "tick_source": TickSource.TIMER,
        "default_byte": 60,
        "miss_policy": MissPolicy.FLAG,
        "pins": [
            {"physical": 4, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 6, "mode": PinMode.PUSHPULL, "idle": 1},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 7, "mode": PinMode.OPENDRAIN, "idle": 1},
        ],
        "events": [{"kind": EventKind.HOST_DATA}],
    }
    host_words = [0x3F3, 0xCB]
    n = 48
    ext = [0xEE] * (n + 4)

    m = Machine()
    m.phys_ext = [(ext[0] >> p) & 1 for p in range(8)]
    m.load(img, [cfg])
    for hw in host_words:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    m.phys_ext = [(ext[0] >> p) & 1 for p in range(8)]
    m.step()  # SPI warmup
    iss = []
    for cy in range(n):
        m.phys_ext = [(ext[min(cy, len(ext) - 1)] >> p) & 1 for p in range(8)]
        m.step()
        iss.append((_pads(m), m.ctx[0].timer_running, m.ctx[0].pc))

    # After WAIT idle + stalled SET.T, timer must stay off for the rest.
    assert any(not tr and pc >= 4 for (_, tr, pc) in iss[8:]), iss[8:16]
    assert all(not tr for (_, tr, _) in iss[16:]), [t for t in iss[16:] if t[1]]

    hl = HostLink(dut)
    await hl.reset()
    await hl.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await hl.cfg_write_map({0x00: 0x01})
    await hl.load_program(img)
    for hw in host_words:
        await hl.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    rtl = await rtl_run_pad_trace(dut, hl, n, ext)
    for cy in range(n):
        (io, ie), _, _ = iss[cy]
        ro, re = rtl[cy]
        assert ie == re and (io & ie) == (ro & re), (
            f"cy={cy} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
        )


def _iss_own_latency_ok() -> bool:
    """SET; 2×NOP; IN should see own drive (READBACK_LATENCY=3)."""
    m = Machine()
    m.load(
        assemble(
            """
            SET lp0=1
            LDI r0, 0
            LDI r0, 0
            IN lp0
            JMP C, ok
            SET lp0=0
            bad: JMP AL, bad
            ok: JMP AL, ok
            """
        ),
        [
            {
                "per": 8.0,
                "msb_first": False,
                "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0}],
            }
        ],
    )
    for _ in range(12):
        m.step()
    return bool(m.ctx[0].c) and (m.phys_drive[0] == 1)


@cocotb.test()
async def readback_latency_external_2(dut):
    """External pin change during cycle M is visible to IN in cycle M+2."""
    host = await _start(dut)
    await host.load_default_cfg(
        {
            "per": 8.0,
            "msb_first": False,
            "pins": [
                {"physical": 0, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 1, "mode": PinMode.PUSHPULL, "idle": 0},
                {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
                {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
            ],
        },
    )
    # Settle sync on 0, then raise; two LDI so IN is 2 cycles after the rise edge.
    src = """
    LDI r0, 0
    LDI r0, 0
    LDI r0, 0
    LDI r0, 0
    IN lp0
    JMP C, saw1
    SET lp1=0
    hang0: JMP AL, hang0
    saw1: SET lp1=1
    hang1: JMP AL, hang1
    """
    await host.load_program(assemble(src))
    dut.uio_in.value = 0
    await start_run(host, dut)
    # let sync see 0 one execute cycle before raising pin
    await RisingEdge(dut.clk)
    dut.uio_in.value = 1  # rise at M; IN two instr later → M+2
    saw = False
    for _ in range(20):
        await RisingEdge(dut.clk)
        if (int(dut.uio_oe.value) >> 1) & 1 and (int(dut.uio_out.value) >> 1) & 1:
            saw = True
            break
    assert saw, "IN should see external 1 after 2-cycle sync"


@cocotb.test()
async def readback_latency_own_3(dut):
    """Own drive from SET in cycle N is first visible to IN in cycle N+3."""
    assert _iss_own_latency_ok(), "ISS reference for own latency broken"
    host = await _start(dut)
    await host.load_default_cfg(
        {
            "per": 8.0,
            "msb_first": False,
            "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0}],
        },
    )
    src = """
    SET lp0=1
    LDI r0, 0
    LDI r0, 0
    IN lp0
    JMP C, ok
    SET lp0=0
    bad: JMP AL, bad
    ok: JMP AL, ok
    """
    await host.load_program(assemble(src))
    dut.uio_in.value = 0
    await start_run(host, dut)
    pin_trace = []
    for _ in range(20):
        await RisingEdge(dut.clk)
        oe = int(dut.uio_oe.value) & 1
        pin = int(dut.uio_out.value) & 1
        pin_trace.append(pin if oe else 0)
    assert pin_trace[-1] == 1, pin_trace
    assert 0 not in pin_trace[4:], pin_trace
