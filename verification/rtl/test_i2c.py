"""i2c_target / i2c_controller programs via HostLink with ISS lockstep."""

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
from lib.lockstep import lockstep_ext as _lockstep_ext
from lib.pads import pin_pair, pin0_trace, iss_pad_trace
from lib.host_fifo import pop_host_word, pop_host_data
from checkers.i2c import *


ALIGN = UO_RUN_LEAD_CYCLES


CLK_NS = 20.0


_SPI_PERIOD_CANDIDATES = (
    2.0,
    2.5,
    3.0,
    3.5,
    4.0,
    4.3,
    5.7,
    6.5,
    7.3,
    8.5,
    9.7,
    10.5,
    12.5,
    14.5,
    16.5,
)


def _i2c_target_cfg():
    return {
        "tick_source": TickSource.PIN_EDGE,
        "tick_pin": 1,
        "tick_on_rise": True,
        "msb_first": True,
        "miss_policy": MissPolicy.STRETCH,
        "clk_en": True,
        "cpol": True,
        "cpha": True,
        "dout_lp": 0,
        "din_lp": 0,
        "clk_lp": 1,
        "pins": [
            {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1},
            {"physical": 1, "mode": PinMode.OPENDRAIN, "idle": 1},
        ],
        "events": [
            {"kind": EventKind.QUAL_FALL_WHILE_HIGH, "pin": 0, "qual_pin": 1},
            {
                "kind": EventKind.QUAL_RISE_WHILE_HIGH,
                "pin": 0,
                "qual_pin": 1,
                "trap": True,
                "vector": 0,
            },
        ],
    }


def _i2c_record_bus(m: Machine, ext: list, sda: int, scl: int, n: int):
    from checkers.i2c import _set_sda_scl

    _set_sda_scl(m, sda, scl)
    for _ in range(n):
        m.step()
        v = 0
        for p in range(8):
            v |= (m.phys_ext[p] & 1) << p
        ext.append(v)


def _i2c_build_ext(cfg, build_fn, host=()):
    """Run ISS-only bus script; return (img, ext) for RTL lockstep."""
    img = assemble((ROOT / "sw" / "programs" / "i2c_target.asm").read_text())
    m = Machine()
    m.load(img, [cfg])
    for hw in host:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    ext: list[int] = []
    build_fn(m, ext)
    return img, ext


@cocotb.test()
async def i2c_target_write_ack_lockstep(dut):
    """I2C target write path: address 0x50 → ACK, lockstep ISS↔RTL."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    from checkers.i2c import _SCL_PHASE

    cfg = _i2c_target_cfg()

    def build(m, ext):
        _i2c_record_bus(m, ext, 1, 1, 8)
        _i2c_record_bus(m, ext, 1, 1, 1)
        _i2c_record_bus(m, ext, 0, 1, _SCL_PHASE)  # START
        for bi in range(7, -1, -1):
            bit = (0x50 >> bi) & 1
            _i2c_record_bus(m, ext, bit, 0, _SCL_PHASE)
            _i2c_record_bus(m, ext, bit, 1, _SCL_PHASE)
            _i2c_record_bus(m, ext, bit, 0, _SCL_PHASE)
        _i2c_record_bus(m, ext, 1, 0, 32)
        _i2c_record_bus(m, ext, 1, 0, _SCL_PHASE)
        _i2c_record_bus(m, ext, 1, 1, _SCL_PHASE)
        _i2c_record_bus(m, ext, 1, 0, _SCL_PHASE)

    img, ext = _i2c_build_ext(cfg, build)
    await _lockstep_ext(dut, img, cfg, ext)


@cocotb.test()
async def i2c_target_read_addr_ack_lockstep(dut):
    """I2C read address 0x51 → ACK lockstep (stop before do_read data XFER)."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    from checkers.i2c import _SCL_PHASE

    cfg = _i2c_target_cfg()

    def build(m, ext):
        _i2c_record_bus(m, ext, 1, 1, 8)
        _i2c_record_bus(m, ext, 0, 1, _SCL_PHASE)  # START
        for bi in range(7, -1, -1):
            bit = (0x51 >> bi) & 1
            _i2c_record_bus(m, ext, bit, 0, _SCL_PHASE)
            _i2c_record_bus(m, ext, bit, 1, _SCL_PHASE)
            _i2c_record_bus(m, ext, bit, 0, _SCL_PHASE)
        # Compare+post ACK, then one ACK sample edge; no further SCL edges
        # so do_read's data XFER does not start mid-lockstep.
        _i2c_record_bus(m, ext, 1, 0, 32)
        _i2c_record_bus(m, ext, 1, 0, _SCL_PHASE)
        _i2c_record_bus(m, ext, 1, 1, _SCL_PHASE)

    img, ext = _i2c_build_ext(cfg, build, host=[0xC3 | 0x100])
    await _lockstep_ext(dut, img, cfg, ext)


def _sda_host(dut) -> int:
    """Host view of OD SDA: 0 if DUT drives low, else release/high."""
    oe = int(dut.uio_oe.value) & 0x1
    out = int(dut.uio_out.value) & 0x1
    if oe and not out:
        return 0
    return 1


async def _i2c_drive(dut, sda: int, scl: int) -> None:
    dut.uio_in.value = (sda & 1) | ((scl & 1) << 1)


async def _i2c_phase(dut, sda: int, scl: int, n: int) -> None:
    await _i2c_drive(dut, sda, scl)
    for _ in range(n):
        await RisingEdge(dut.clk)


@cocotb.test()
async def i2c_target_addr_mismatch_nack_lockstep(dut):
    """Wrong address → NACK bit lockstep."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    from checkers.i2c import _SCL_PHASE

    cfg = _i2c_target_cfg()

    def build(m, ext):
        _i2c_record_bus(m, ext, 1, 1, 8)
        _i2c_record_bus(m, ext, 0, 1, _SCL_PHASE)
        for bi in range(7, -1, -1):
            bit = (0x22 >> bi) & 1  # not 0x50
            _i2c_record_bus(m, ext, bit, 0, _SCL_PHASE)
            _i2c_record_bus(m, ext, bit, 1, _SCL_PHASE)
            _i2c_record_bus(m, ext, bit, 0, _SCL_PHASE)
        _i2c_record_bus(m, ext, 1, 0, 32)
        _i2c_record_bus(m, ext, 1, 0, _SCL_PHASE)
        _i2c_record_bus(m, ext, 1, 1, _SCL_PHASE)
        _i2c_record_bus(m, ext, 1, 0, _SCL_PHASE)

    img, ext = _i2c_build_ext(cfg, build)
    await _lockstep_ext(dut, img, cfg, ext)


@cocotb.test()
async def i2c_target_start_stop_trap_lockstep(dut):
    """START then STOP trap returns to idle; pin lockstep."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    from checkers.i2c import _SCL_PHASE

    cfg = _i2c_target_cfg()

    def build(m, ext):
        _i2c_record_bus(m, ext, 1, 1, 8)
        _i2c_record_bus(m, ext, 0, 1, _SCL_PHASE)  # START
        _i2c_record_bus(m, ext, 0, 1, 4)
        _i2c_record_bus(m, ext, 1, 1, _SCL_PHASE)  # STOP (SDA rise while SCL high)
        _i2c_record_bus(m, ext, 1, 1, 16)

    img, ext = _i2c_build_ext(cfg, build)
    await _lockstep_ext(dut, img, cfg, ext)


@cocotb.test()
async def i2c_target_stretch_while_host_late_lockstep(dut):
    """After address ACK, pause SCL low long enough for MISS stretch; lockstep."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    from checkers.i2c import _SCL_PHASE

    cfg = _i2c_target_cfg()

    def build(m, ext):
        _i2c_record_bus(m, ext, 1, 1, 8)
        _i2c_record_bus(m, ext, 0, 1, _SCL_PHASE)
        for bi in range(7, -1, -1):
            bit = (0x50 >> bi) & 1
            _i2c_record_bus(m, ext, bit, 0, _SCL_PHASE)
            _i2c_record_bus(m, ext, bit, 1, _SCL_PHASE)
            _i2c_record_bus(m, ext, bit, 0, _SCL_PHASE)
        _i2c_record_bus(m, ext, 1, 0, 32)
        _i2c_record_bus(m, ext, 1, 0, _SCL_PHASE)
        _i2c_record_bus(m, ext, 1, 1, _SCL_PHASE)
        # Host late: hold SCL low for many edges' worth while target stretches.
        _i2c_record_bus(m, ext, 1, 0, _SCL_PHASE * 4)
        for bi in range(7, -1, -1):
            bit = (0xA5 >> bi) & 1
            _i2c_record_bus(m, ext, bit, 0, _SCL_PHASE)
            _i2c_record_bus(m, ext, bit, 1, _SCL_PHASE)
            _i2c_record_bus(m, ext, bit, 0, _SCL_PHASE)

    img, ext = _i2c_build_ext(cfg, build)
    await _lockstep_ext(dut, img, cfg, ext)


@cocotb.test()
async def i2c_controller_write_byte_lockstep(dut):
    """i2c_controller.asm writes address+data to OD target model; ISS↔RTL."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "i2c_controller.asm").read_text())
    cfg = {
        "per": 4.0,
        "tick_source": TickSource.TIMER,
        "msb_first": True,
        "miss_policy": MissPolicy.FLAG,
        "clk_en": True,
        "cpol": True,
        "cpha": True,
        "dout_lp": 0,
        "din_lp": 0,
        "clk_lp": 1,
        "pins": [
            {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1},
            {"physical": 1, "mode": PinMode.OPENDRAIN, "idle": 1},
        ],
        "events": [{"kind": EventKind.HOST_DATA}],
    }
    # Target ACK: hold SDA low during ACK slots via ext when not driven.
    # Controller drives both; leave SDA released (1) so ACK=0 must come from
    # a model — use ext=0 on SDA during ACK windows is fragile. Simpler: tie
    # SDA low always so every ACK samples 0 (NACK path not taken).
    n = 200
    ext = [0x00] * n  # SDA=0, SCL=0 external pull favors ACK
    await _lockstep_ext(dut, img, cfg, ext, host=[0x50, 0xA5 | 0x100], align=0)


def _miso_pad(dut) -> int:
    """Host view of MISO (pad 0): driven level if OE, else pull-up 1."""
    oe = int(dut.uio_oe.value) & 0xFF
    out = int(dut.uio_out.value) & 0xFF
    if oe & 0x1:
        return out & 0x1
    return 1


def _cfg():
    return {
        "tick_source": TickSource.PIN_EDGE,
        "tick_pin": 1,
        "tick_on_rise": True,
        "msb_first": True,
        "miss_policy": MissPolicy.STRETCH,
        "clk_en": True,
        "cpol": True,
        "cpha": True,
        "dout_lp": 0,
        "din_lp": 0,
        "clk_lp": 1,
        "pins": [
            {"physical": 0, "mode": PinMode.OPENDRAIN, "idle": 1},
            {"physical": 1, "mode": PinMode.OPENDRAIN, "idle": 1},
        ],
        "events": [
            {"kind": EventKind.QUAL_FALL_WHILE_HIGH, "pin": 0, "qual_pin": 1},
            {
                "kind": EventKind.QUAL_RISE_WHILE_HIGH,
                "pin": 0,
                "qual_pin": 1,
                "trap": True,
                "vector": 0,
            },
        ],
    }


def _sda_host(oe: int, out: int, ext_sda: int) -> int:
    """I2C host view: DUT OD pull-low wins; else external/release level."""
    dut_low = bool((oe & 1) and not (out & 1))
    return 0 if dut_low else (ext_sda & 1)


@cocotb.test()
async def i2c_target_read_data_byte_nack_stop(dut):
    """Host samples SDA at SCL rise: addr ACK, data 0xC3, NACK, STOP — ISS==RTL."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    from checkers.i2c import (
        _SCL_PHASE,
        i2c_clock_byte_msb,
        i2c_clock_in_byte_msb,
        i2c_idle,
        i2c_master_nack,
        i2c_start,
        i2c_stop,
    )

    cfg = _cfg()
    host_words = [0xC3 | 0x100]
    img = assemble((ROOT / "sw" / "programs" / "i2c_target.asm").read_text())

    # ISS checker
    m2 = Machine()
    m2.load(img, [cfg])
    m2.host_push(0xC3, last=True)
    i2c_idle(m2, 8)
    i2c_start(m2)
    assert i2c_clock_byte_msb(m2, 0x51, sample_ack=True) == 0
    for _ in range(40):
        m2.step()
        ta = m2.ctx[0].timed_active
        if ta and ta.kind == "xfer" and ta.job and ta.job.n_bits == 8:
            break
    assert i2c_clock_in_byte_msb(m2) == 0xC3
    i2c_master_nack(m2)
    i2c_stop(m2)

    # Build ext
    m = Machine()
    m.load(img, [cfg])
    m.host_push(0xC3, last=True)
    ext: list[int] = []

    def step_rec(n=1):
        for _ in range(n):
            m.step()
            v = 0
            for p in range(8):
                v |= (m.phys_ext[p] & 1) << p
            ext.append(v)

    def set_pins(sda, scl):
        m.phys_ext[0] = sda
        m.phys_ext[1] = scl

    set_pins(1, 1)
    step_rec(8)
    set_pins(1, 1)
    step_rec(1)
    set_pins(0, 1)
    step_rec(_SCL_PHASE)
    for bi in range(7, -1, -1):
        bit = (0x51 >> bi) & 1
        set_pins(bit, 0)
        step_rec(_SCL_PHASE)
        set_pins(bit, 1)
        step_rec(_SCL_PHASE)
        set_pins(bit, 0)
        step_rec(_SCL_PHASE)
    for _ in range(32):
        step_rec(1)
        ta = m.ctx[0].timed_active
        if ta is not None and ta.kind == "xfer" and ta.job and ta.job.n_bits == 1:
            break
    set_pins(1, 0)
    step_rec(_SCL_PHASE)
    set_pins(1, 1)
    step_rec(_SCL_PHASE)
    set_pins(1, 0)
    step_rec(_SCL_PHASE)
    for _ in range(40):
        step_rec(1)
        ta = m.ctx[0].timed_active
        if ta and ta.kind == "xfer" and ta.job and ta.job.n_bits == 8:
            break
    for _ in range(8):
        set_pins(1, 0)
        step_rec(_SCL_PHASE)
        set_pins(1, 1)
        step_rec(_SCL_PHASE)
        set_pins(1, 0)
        step_rec(_SCL_PHASE)
    set_pins(1, 0)
    step_rec(_SCL_PHASE)
    set_pins(1, 1)
    step_rec(_SCL_PHASE)
    set_pins(1, 0)
    step_rec(_SCL_PHASE)
    set_pins(0, 1)
    step_rec(_SCL_PHASE)
    set_pins(1, 1)
    step_rec(_SCL_PHASE)
    step_rec(16)

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(img)
    await host.push(0xC3, last=True)
    dut.uio_in.value = ext[0] if ext else 0
    await start_run(host, dut)

    rtl_out: list[tuple[int, int]] = []
    for cy in range(len(ext)):
        e = ext[min(cy, len(ext) - 1)]
        dut.uio_in.value = e
        await RisingEdge(dut.clk)
        rtl_out.append(rtl_pads(dut))

    m3 = Machine()
    m3.load(img, [cfg])
    m3.host_push(0xC3, last=True)
    iss_bits: list[int] = []
    rtl_bits: list[int] = []
    prev = 1
    for src, e in enumerate(ext):
        m3.phys_ext = [(e >> p) & 1 for p in range(8)]
        m3.step()
        scl = (e >> 1) & 1
        if prev == 0 and scl == 1:
            ext_sda = e & 1
            iss_oe = 1 if m3.phys_oe[0] else 0
            iss_out = m3.phys_drive[0] & 1
            iss_bits.append(_sda_host(iss_oe, iss_out, ext_sda))
            out, oe = rtl_out[src]
            rtl_bits.append(_sda_host(oe, out, ext_sda))
        prev = scl

    assert len(iss_bits) >= 9 + 8 + 1, len(iss_bits)

    def bits_to_byte(bits):
        v = 0
        for b in bits:
            v = (v << 1) | b
        return v

    assert bits_to_byte(iss_bits[0:8]) == 0x51  # address
    assert iss_bits[8] == 0  # ACK
    assert bits_to_byte(iss_bits[9:17]) == 0xC3
    # Full host-view lockstep including data phase (the former "limit").
    assert rtl_bits == iss_bits, (
        f"SDA@SCL-rise diverge first@"
        f"{next(i for i in range(len(iss_bits)) if rtl_bits[i] != iss_bits[i])}: "
        f"RTL={rtl_bits} ISS={iss_bits}"
    )
