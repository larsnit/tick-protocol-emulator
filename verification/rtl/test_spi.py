"""spi_target / spi_controller programs, MISO timing, and max SCLK."""

from __future__ import annotations

from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, FallingEdge, Timer
from cocotb.utils import get_sim_time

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


def _spi_target_cfg():
    return {
        "tick_source": TickSource.PIN_EDGE,
        "tick_pin": 2,
        "tick_on_rise": True,
        "msb_first": True,
        "miss_policy": MissPolicy.SEND_DEFAULT,
        "default_byte": 0xFF,
        "clk_en": True,
        "cpol": False,
        "cpha": False,
        "dout_lp": 0,
        "din_lp": 1,
        "clk_lp": 2,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 3, "mode": PinMode.INPUT, "idle": 1},
        ],
        "events": [
            {"kind": EventKind.EDGE_FALL, "pin": 3},
            {"kind": EventKind.EDGE_RISE, "pin": 3, "trap": True, "vector": 9},
        ],
    }


def _spi_controller_cfg(*, per: float, cpol: bool, cpha: bool):
    return {
        "per": per,
        "tick_source": TickSource.TIMER,
        "msb_first": True,
        "miss_policy": MissPolicy.FLAG,
        "clk_en": True,
        "cpol": cpol,
        "cpha": cpha,
        "dout_lp": 0,
        "din_lp": 1,
        "clk_lp": 2,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0 if not cpol else 1},
            {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 1},
        ],
        "events": [{"kind": EventKind.HOST_DATA}],
    }


def _pin_pair(m: Machine):
    out = oe = 0
    for p in range(8):
        if m.phys_oe[p]:
            oe |= 1 << p
            out |= (m.phys_drive[p] & 1) << p
    return out, oe


async def _lockstep_ext(dut, img, cfg, ext, host=(), *, check=True, align: int | None = None):
    """Offline ISS vs RTL registered pads.

    ``align`` (default ``ALIGN``) shifts the pad compare: ISS cycle i ↔ RTL
    cycle i+align. Timer-driven controller tests often need ``align=0`` (drive
    already stable in the registered pads on the execute edge); pin-edge target
    tests need the default pad lag.
    """
    if align is None:
        align = ALIGN
    host_words = host
    m = Machine()
    m.load(img, [cfg])
    for hw in host_words:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    iss = []
    for cy in range(len(ext)):
        m.phys_ext = [(ext[cy] >> p) & 1 for p in range(8)]
        m.step()
        iss.append(_pin_pair(m))

    hl = HostLink(dut)
    await hl.reset()
    await hl.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await hl.cfg_write_map({0x00: 0x01})
    await hl.load_program(img)
    for hw in host_words:
        await hl.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = ext[0] if ext else 0
    await start_run(hl, dut)
    rtl = []
    for cy in range(len(ext) + align):
        dut.uio_in.value = ext[min(cy, len(ext) - 1)]
        await RisingEdge(dut.clk)
        rtl.append(rtl_pads(dut))
    if check:
        for i, (io, ie) in enumerate(iss):
            ro, re = rtl[i + align]
            assert ie == re and (io & ie) == (ro & re), (
                f"cy={i} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
            )
    return iss, rtl


@cocotb.test()
async def spi_target_engine_clock_lockstep(dut):
    """spi_target.asm + CLK_EN: MISO default 0xFF locksteps ISS on RTL."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "spi_target.asm").read_text())
    cfg = _spi_target_cfg()
    half = 4
    ext = []
    # CS high settle, then CS low + 8 SCLK periods (both edges).
    for _ in range(8):
        ext.append(0x08)  # CS high, SCLK low
    for _ in range(4):
        ext.append(0x00)  # CS low, SCLK low
    for _ in range(8):
        for _h in range(half):
            ext.append(0x00)  # SCLK low (drive edge for CPHA=0 trailing)
        for _h in range(half):
            ext.append(0x04)  # SCLK high (sample)
    for _ in range(8):
        ext.append(0x08)  # CS high
    await _lockstep_ext(dut, img, cfg, ext)


def _sda_host(dut) -> int:
    """Host view of OD SDA: 0 if DUT drives low, else release/high."""
    oe = int(dut.uio_oe.value) & 0x1
    out = int(dut.uio_out.value) & 0x1
    if oe and not out:
        return 0
    return 1


@cocotb.test()
async def spi_controller_modes_lockstep(dut):
    """spi_controller.asm: all four CPOL/CPHA modes lockstep vs ISS at PER=4."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "spi_controller.asm").read_text())
    for cpol in (False, True):
        for cpha in (False, True):
            cfg = _spi_controller_cfg(per=4.0, cpol=cpol, cpha=cpha)
            # MISO tied high; host pushes one byte then LAST empty ends.
            n = 80
            idle_clk = 0x04 if cpol else 0x00
            ext = [(idle_clk | 0x02)] * n  # MISO=1, CS driven by DUT
            await _lockstep_ext(dut, img, cfg, ext, host=[0xA5 | 0x100], align=0)


@cocotb.test()
async def spi_controller_max_sclk(dut):
    """Find the smallest PER where spi_controller.asm locksteps ISS↔RTL.

    Reports max SCLK = f_clk / (2·PER) for engine-clock mode-0.
    """
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "spi_controller.asm").read_text())
    best = None
    for per in (1.0, 2.0, 3.0, 4.0):
        cfg = _spi_controller_cfg(per=per, cpol=False, cpha=False)
        n = 80
        ext = [0x02] * n
        try:
            await _lockstep_ext(dut, img, cfg, ext, host=[0x3C | 0x100], align=0)
            best = per
            break
        except AssertionError as e:
            dut._log.info(f"PER={per} lockstep fail: {e}")
    assert best is not None, "no PER in 1..4 locksteps"
    mhz = 50.0 / (2.0 * best)
    dut._log.info(f"max_sclk_ctrl: min lockstep PER={best} → {mhz:.1f} MHz SCLK @ 50 MHz clk")


def _miso_pad(dut) -> int:
    """Host view of MISO (pad 0): driven level if OE, else pull-up 1."""
    oe = int(dut.uio_oe.value) & 0xFF
    out = int(dut.uio_out.value) & 0xFF
    if oe & 0x1:
        return out & 0x1
    return 1


async def _pop_host_rx(host: HostLink) -> int | None:
    got = await host.pull()
    if got is None:
        return None
    tag, data = got
    return (data & 0xFF) | ((tag & 3) << 8)


def _spi_half_lens(period_clk: float, n_halves: int) -> list[int]:
    """Integer half lengths whose mean is period_clk/2 (non-integer period)."""
    target = period_clk / 2.0
    acc = 0.0
    out: list[int] = []
    for i in range(n_halves):
        want = target * (i + 1)
        n = int(want - acc + 1e-9)
        if n < 1:
            n = 1
        out.append(n)
        acc += n
    return out


def _spi_max_ext(
    *,
    period_clk: float,
    cpol: bool,
    cpha: bool,
    mosi_bytes: list[int],
    phase_clk: int = 1,
) -> tuple[list[int], list[int]]:
    """Build CS/SCLK/MOSI ext; return (ext, indices of SCLK rising edges).

    Half lengths average to period/2 so the SCLK period is non-integer in clk.
    Modes 0 and 3 both sample on rising (SCLK pad bit → 1).
    """
    idle = 0x04 if cpol else 0x00
    active = 0x00 if cpol else 0x04
    ext: list[int] = []
    rise_idx: list[int] = []
    for _ in range(8):
        ext.append(0x08 | idle)
    for _ in range(6 + phase_clk):
        ext.append(idle)
    n_bits = 8 * len(mosi_bytes)
    halves = _spi_half_lens(period_clk, n_bits * 2)
    for bit_i in range(n_bits):
        by = bit_i // 8
        bi = 7 - (bit_i % 8)
        mosi = (mosi_bytes[by] >> bi) & 1
        h0 = halves[bit_i * 2]
        h1 = halves[bit_i * 2 + 1]
        if not cpha:
            # Mode 0: setup on idle(low), sample on rise to active(high).
            for _ in range(h0):
                ext.append(idle | ((mosi & 1) << 1))
            rise_idx.append(len(ext))
            for _ in range(h1):
                ext.append(active | ((mosi & 1) << 1))
        else:
            # Mode 3: leading fall to active(low), sample on rise to idle(high).
            for _ in range(h0):
                ext.append(active | ((mosi & 1) << 1))
            rise_idx.append(len(ext))
            for _ in range(h1):
                ext.append(idle | ((mosi & 1) << 1))
    for _ in range(24):
        ext.append(idle)
    for _ in range(16):
        ext.append(0x08 | idle)
    return ext, rise_idx


async def _spi_target_async_xfer(
    dut,
    img,
    cfg,
    *,
    period_clk: float,
    cpol: bool,
    cpha: bool,
    mosi_bytes: list[int],
    expect_miso: list[int] | None,
    host: list[int] = (),
    phase_clk: int = 1,
) -> list[int]:
    """Host-style max-SCLK probe: non-integer period, sample MISO at SCLK rise.

    MOSI-only: ISS↔RTL pin lockstep (target must track MOSI/SCLK).
    MOSI+MISO: also require host-sampled MISO bytes == expect_miso.
    """
    host_words = list(host)
    ext, rise_idx = _spi_max_ext(
        period_clk=period_clk,
        cpol=cpol,
        cpha=cpha,
        mosi_bytes=mosi_bytes,
        phase_clk=phase_clk,
    )

    # ISS must receive the MOSI payload (proves the ext is a valid receive path).
    m = Machine()
    m.load(img, [cfg])
    for hw in host_words:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    iss_miso_bits: list[int] = []
    for cy, e in enumerate(ext):
        m.phys_ext = [(e >> p) & 1 for p in range(8)]
        m.step()
        if cy in rise_idx and len(iss_miso_bits) < 8 * len(mosi_bytes):
            iss_miso_bits.append(m.phys_drive[0] & 1 if m.phys_oe[0] else 1)
    iss_rx: list[int] = []
    while True:
        w = m.host_pop()
        if w is None:
            break
        if int(w.tag) == 0:
            iss_rx.append(w.data & 0xFF)
        if int(w.tag) == 1:
            break
    assert any(b in iss_rx for b in mosi_bytes), (
        f"ISS RX@{period_clk} {iss_rx} missing MOSI {mosi_bytes}"
    )

    # Pin lockstep = MOSI receive path on RTL.
    await _lockstep_ext(dut, img, cfg, ext, host=host_words)

    if expect_miso is None:
        return []

    # Re-run for host-style MISO sample at each SCLK rising edge.
    # Sample MISO with a Timer offset so we never race the chip's clk-edge
    # update (host model must not sample on the same edge the DUT changes it).
    hl = HostLink(dut)
    await hl.reset()
    await hl.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await hl.cfg_write_map({0x00: 0x01})
    await hl.load_program(img)
    for hw in host_words:
        await hl.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = ext[0] if ext else 0
    await start_run(hl, dut)

    # Drive SCLK mid-cycle (sub-cycle offset from clk) so the host sample
    # never shares the chip's MISO-update clk edge.
    half_ns = CLK_NS / 2.0
    rtl_miso_bits: list[int] = []
    for cy in range(len(ext) + ALIGN):
        e = ext[min(cy, len(ext) - 1)]
        await RisingEdge(dut.clk)
        await Timer(half_ns, unit="ns")
        dut.uio_in.value = e
        src = cy - ALIGN
        if src in rise_idx and len(rtl_miso_bits) < 8 * len(mosi_bytes):
            rtl_miso_bits.append(_miso_pad(dut))

    def _pack(bits: list[int]) -> list[int]:
        out = []
        for i in range(len(mosi_bytes)):
            v = 0
            for b in bits[i * 8 : (i + 1) * 8]:
                v = (v << 1) | b
            out.append(v & 0xFF)
        return out

    rtl_miso = _pack(rtl_miso_bits)
    iss_miso = _pack(iss_miso_bits)
    assert iss_miso == expect_miso, f"ISS MISO@{period_clk}: {iss_miso} want {expect_miso}"
    assert rtl_miso == expect_miso, f"RTL MISO@{period_clk}: {rtl_miso} want {expect_miso}"
    return rtl_miso


def _spi_max_cfg(*, cpol: bool, cpha: bool) -> dict:
    """SEND_DEFAULT + large PER so slow SCLK halves do not MISS mid-byte."""
    cfg = _spi_target_cfg()
    cfg["cpol"] = cpol
    cfg["cpha"] = cpha
    cfg["pins"][2]["idle"] = 1 if cpol else 0
    cfg["per"] = 64.0
    return cfg


@cocotb.test()
async def spi_target_max_sclk_modes_0_and_3(dut):
    """Host-style max SCLK: sample MISO at SCLK rising; SCLK not clk-locked.

    Reports smallest passing period (clk cycles) separately for:
      MOSI-only (target receive) and MOSI+MISO (target send), modes 0 and 3.
    Phase offset 0.37·clk so edges fall between clk edges.
    """
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "spi_target.asm").read_text())
    results = {}
    for mode, cpol, cpha in (("mode0", False, False), ("mode3", True, True)):
        best_rx = None
        for period in _SPI_PERIOD_CANDIDATES:
            try:
                await _spi_target_async_xfer(
                    dut,
                    img,
                    _spi_max_cfg(cpol=cpol, cpha=cpha),
                    period_clk=period,
                    cpol=cpol,
                    cpha=cpha,
                    mosi_bytes=[0xA5, 0x3C],
                    expect_miso=None,  # MOSI-only: lockstep receive path
                    phase_clk=1,
                )
                best_rx = period
                break
            except AssertionError as e:
                dut._log.info(f"{mode} MOSI-only period={period} fail: {e}")
        assert best_rx is not None, f"{mode} MOSI-only: no period passed"

        # Alternating MISO (host FIFO) so a stale bit fails the sample check.
        host_alt = [0xAA, 0x55 | 0x100]
        expect_alt = [0xAA, 0x55]
        best_both = None
        for period in _SPI_PERIOD_CANDIDATES:
            try:
                await _spi_target_async_xfer(
                    dut,
                    img,
                    _spi_max_cfg(cpol=cpol, cpha=cpha),
                    period_clk=period,
                    cpol=cpol,
                    cpha=cpha,
                    mosi_bytes=[0xA5, 0x3C],
                    expect_miso=expect_alt,
                    host=host_alt,
                    phase_clk=1,
                )
                best_both = period
                break
            except AssertionError as e:
                dut._log.info(f"{mode} MOSI+MISO period={period} fail: {e}")
        assert best_both is not None, f"{mode} MOSI+MISO: no period passed"

        results[mode] = {
            "mosi_only": (best_rx, 50.0 / best_rx),
            "mosi_miso": (best_both, 50.0 / best_both),
        }
        dut._log.info(
            f"max_sclk_target_{mode}: MOSI-only period={best_rx} → {50.0 / best_rx:.2f} MHz; "
            f"MOSI+MISO period={best_both} → {50.0 / best_both:.2f} MHz @ 50 MHz clk"
        )
    dut._log.info(f"SPI_TARGET_MAX_SCLK {results!r}")
    await _spi_target_async_xfer(
        dut,
        img,
        _spi_max_cfg(cpol=False, cpha=False),
        period_clk=results["mode0"]["mosi_miso"][0],
        cpol=False,
        cpha=False,
        mosi_bytes=[0xA5, 0x5A],
        expect_miso=[0xAA, 0x55],
        host=[0xAA, 0x55 | 0x100],
        phase_clk=3,
    )


_ALT_MOSI = [0xA5, 0x3C]


_ALT_MISO = [0xAA, 0x55]


_HALF_NS = 85.0


_N_PHASES = 8


def _pack_uio(*, cs: int, sclk: int, mosi: int = 0) -> int:
    return ((cs & 1) << 3) | ((sclk & 1) << 2) | ((mosi & 1) << 1)


def _now_ns() -> float:
    return float(get_sim_time(units="ns"))


@cocotb.test()
async def spi_target_miso_sclk_to_change_delay(dut):
    """Sub-cycle phases: SCLK-fall → MISO change delay (ns) and margin to sample rise.

    Drives SCLK with Timer at 8 offsets within one clk period (not whole-cycle
    phase_clk steps). Mode 0: launch=fall, sample=rise.
    """
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "spi_target.asm").read_text())
    cfg = _spi_max_cfg(cpol=False, cpha=False)
    host_words = [0xAA, 0x55 | 0x100]

    delays_ns: list[float] = []
    margins_ns: list[float] = []  # MISO change → next host sample (rise)

    for phase_i in range(_N_PHASES):
        phase_ns = phase_i * (CLK_NS / _N_PHASES)
        hl = HostLink(dut)
        await hl.reset()
        await hl.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
        await hl.cfg_write_map({0x00: 0x01})
        await hl.load_program(img)
        for hw in host_words:
            await hl.push(hw & 0xFF, last=bool(hw & 0x100))
        dut.uio_in.value = ((1 & 1) << 3)  # CS high before RUN
        await start_run(hl, dut)

        # Align to a clk edge, then offset SCLK by phase_ns within the period.
        await RisingEdge(dut.clk)
        if phase_ns > 0:
            await Timer(phase_ns, unit="ns")

        # CS high, then select; leave time for WAIT→SET.E→PULL→XFER first bit.
        dut.uio_in.value = _pack_uio(cs=1, sclk=0)
        await Timer(_HALF_NS, unit="ns")
        dut.uio_in.value = _pack_uio(cs=0, sclk=0)
        await Timer(4 * CLK_NS, unit="ns")

        step = 1.0  # 1 ns poll
        prev_miso = _miso_pad(dut)

        async def _hold(sclk: int, hold_ns: float, *, note_change_from_fall=None):
            """Hold SCLK; return (t_change_ns or None, final_miso)."""
            nonlocal prev_miso
            t_change = None
            elapsed = 0.0
            while elapsed < hold_ns - 0.5:
                await Timer(step, unit="ns")
                elapsed += step
                cur = _miso_pad(dut)
                if cur != prev_miso and t_change is None:
                    t_change = _now_ns()
                    prev_miso = cur
            return t_change

        # Mode 0: first rise samples bit 0 (already driven on XFER active).
        dut.uio_in.value = _pack_uio(cs=0, sclk=1)
        await _hold(1, _HALF_NS)

        # Subsequent bits: fall = launch next MISO; rise = host sample.
        for _ in range(15):
            dut.uio_in.value = _pack_uio(cs=0, sclk=0)
            t_fall = _now_ns()
            t_change = await _hold(0, _HALF_NS)
            dut.uio_in.value = _pack_uio(cs=0, sclk=1)
            t_rise = _now_ns()
            # Late change during high half still counts (after sample → neg margin).
            t_late = await _hold(1, _HALF_NS)
            if t_change is None and t_late is not None:
                t_change = t_late
            if t_change is not None:
                delays_ns.append(t_change - t_fall)
                margins_ns.append(t_rise - t_change)

        dut.uio_in.value = _pack_uio(cs=1, sclk=0)
        await Timer(2 * CLK_NS, unit="ns")

    assert delays_ns, "no MISO transitions observed"
    dmin, dmax = min(delays_ns), max(delays_ns)
    mmin = min(margins_ns) if margins_ns else float("nan")
    mmax = max(margins_ns) if margins_ns else float("nan")
    dut._log.info(
        f"MISO_TIMING_NS period_half={_HALF_NS}ns phases={_N_PHASES} "
        f"SCLK_fall→MISO min={dmin:.1f}ns max={dmax:.1f}ns "
        f"margin_to_sample_rise min={mmin:.1f}ns max={mmax:.1f}ns "
        f"(launch=fall sample=rise; {_N_PHASES} sub-cycle offsets in {CLK_NS}ns clk)"
    )
    # Sync (~2 clk) + registered drive → ~40–60 ns at 50 MHz, not same-cycle.
    assert dmin >= CLK_NS, f"delay {dmin}ns too small — likely measuring race"
    assert dmax <= 4 * CLK_NS, (dmin, dmax)


async def _sample_miso_at_rises(
    dut, img, cfg, *, period_clk: float, host: list[int], phase_clk: int = 1
) -> list[int]:
    """Host-sample MISO at each SCLK rise (no pin lockstep). Returns packed bytes.

    SCLK (via uio) is driven mid-cycle so the sample never shares the chip's
    MISO-update clk edge.
    """
    host_words = list(host)
    ext, rise_idx = _spi_max_ext(
        period_clk=period_clk,
        cpol=False,
        cpha=False,
        mosi_bytes=_ALT_MOSI,
        phase_clk=phase_clk,
    )
    hl = HostLink(dut)
    await hl.reset()
    await hl.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await hl.cfg_write_map({0x00: 0x01})
    await hl.load_program(img)
    for hw in host_words:
        await hl.push(hw & 0xFF, last=bool(hw & 0x100))
    dut.uio_in.value = ((1 & 1) << 3)  # CS high before RUN
    await start_run(hl, dut)
    half_ns = CLK_NS / 2.0
    bits: list[int] = []
    align = UO_RUN_LEAD_CYCLES
    for cy in range(len(ext) + align):
        e = ext[min(cy, len(ext) - 1)]
        await RisingEdge(dut.clk)
        await Timer(half_ns, unit="ns")
        dut.uio_in.value = e
        src = cy - align
        if src in rise_idx and len(bits) < 16:
            bits.append(_miso_pad(dut))
    out = []
    for i in range(2):
        v = 0
        for b in bits[i * 8 : (i + 1) * 8]:
            v = (v << 1) | b
        out.append(v & 0xFF)
    return out


@cocotb.test()
async def spi_target_cpha0_pipelined_xfer_miso_aa_55(dut):
    """CPHA=0 pipelined XFER: host samples 0xAA then 0x55 (not mid-byte clobber)."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "spi_target.asm").read_text())
    cfg = _spi_max_cfg(cpol=False, cpha=False)
    host_words = [0xAA, 0x55 | 0x100]
    got = await _spi_target_async_xfer(
        dut,
        img,
        cfg,
        period_clk=8.5,
        cpol=False,
        cpha=False,
        mosi_bytes=_ALT_MOSI,
        expect_miso=_ALT_MISO,
        host=host_words,
        phase_clk=1,
    )
    assert got == _ALT_MISO, got


@cocotb.test()
async def spi_target_miso_negative_short_period_bit_error(dut):
    """Shorten SCLK until host-sampled MISO bits fail (alternating payload)."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    img = assemble((ROOT / "sw" / "programs" / "spi_target.asm").read_text())
    cfg = _spi_max_cfg(cpol=False, cpha=False)
    host_words = [0xAA, 0x55 | 0x100]

    periods = list(_SPI_PERIOD_CANDIDATES) + [4.0, 3.5, 3.0, 2.5, 2.0]
    periods = sorted(set(periods), reverse=True)

    best_mosi = None
    best_both_sim = None  # mid-cycle host sample floor
    first_fail_period = None
    first_fail_got = None

    for period in periods:
        try:
            await _spi_target_async_xfer(
                dut,
                img,
                cfg,
                period_clk=period,
                cpol=False,
                cpha=False,
                mosi_bytes=_ALT_MOSI,
                expect_miso=None,
                host=host_words,
                phase_clk=1,
            )
            best_mosi = period
        except AssertionError:
            pass

        try:
            await _spi_target_async_xfer(
                dut,
                img,
                cfg,
                period_clk=period,
                cpol=False,
                cpha=False,
                mosi_bytes=_ALT_MOSI,
                expect_miso=_ALT_MISO,
                host=host_words,
                phase_clk=1,
            )
            best_both_sim = period
        except AssertionError:
            pass

        got = await _sample_miso_at_rises(
            dut, img, cfg, period_clk=period, host=host_words, phase_clk=1
        )
        if got != _ALT_MISO and first_fail_period is None:
            first_fail_period = period
            first_fail_got = got

    assert best_mosi is not None
    assert best_both_sim is not None
    assert first_fail_period is not None
    assert first_fail_got != _ALT_MISO

    # Guaranteed MOSI+MISO: period 8 (f_clk/8) — sync jitter + out delay + host setup.
    guaranteed = 8.0
    dut._log.info(
        f"SPI_MISO_LIMITS MOSI-only_sim period={best_mosi} → {50.0 / best_mosi:.2f} MHz; "
        f"MOSI+MISO_sim period={best_both_sim} → {50.0 / best_both_sim:.2f} MHz; "
        f"MOSI+MISO_guaranteed period={guaranteed} → {50.0 / guaranteed:.2f} MHz; "
        f"first_MISO_bit_error period={first_fail_period} got={first_fail_got}"
    )
    assert best_both_sim <= guaranteed
