"""G0-5: SPI protocol tests (PERF-02, -03, -04, -13; VER-06, VER-10).

Programs and configuration from sw/programs/v2/spi_*.asm. The chip is driven
only through Chip.step(pad_in) and the host-link calls; external devices are
the models in verification/bus/spi.py. Random phase against clk, three seeds.
Thread 0 pads: LP0..LP3 = pads 0..3.
"""

from __future__ import annotations

import random

import pytest

from tick.isa import PushTag
from tick.iss2 import Chip

from progs import build
from verification.bus.harness import Bench, Host
from verification.bus.spi import SpiController, SpiTarget

SEEDS = [5, 6, 7]
MODES = [0, 1, 2, 3]


def _rnd_bytes(rnd, n):
    return [rnd.randrange(256) for _ in range(n)]


# ---------------------------------------------------------------------------
# chip = controller (spi_controller.asm): MOSI 0, MISO 1, SCLK 2, CS 3
# ---------------------------------------------------------------------------


def _controller_run(seed, mode, per, smp_dly, n=6, t_co=1.0):
    rnd = random.Random(seed * 10 + mode)
    cpol, cpha = mode >> 1, mode & 1
    tx, replies = _rnd_bytes(rnd, n), _rnd_bytes(rnd, n)
    img, cfg = build("spi_controller", None, {"cpol": cpol, "cpha": cpha, "per": per,
                                              "smp_dly": smp_dly})
    chip = Chip(img, cfg)
    chip.enable, chip.run = [True, False], True
    host = Host(chip, 0)
    host.send(tx, last_on_final=True)
    tgt = SpiTarget(cs=3, sclk=2, mosi=0, miso=1, cpol=cpol, cpha=cpha,
                    replies=list(replies), t_co=t_co, phase=rnd.random())
    b = Bench(chip, [tgt], [host])
    b.step(int(per * 2 * 9 * (n + 2)) + 60)
    return b, tgt, host, tx, replies


def _sclk_half_periods(b, pad=2, cs=3):
    """SCLK half periods while CS is low."""
    line, sel = b.line(pad), b.line(cs)
    edges = [i for i in range(1, len(line)) if line[i] != line[i - 1] and sel[i] == 0]
    return [y - x for x, y in zip(edges, edges[1:])]


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("mode", MODES)
def test_PERF02_controller_writes_at_f4(seed, mode):
    b, tgt, _host, tx, _ = _controller_run(seed, mode, 2.0, 0)
    assert tgt.received == tx
    halves = _sclk_half_periods(b)
    assert halves and max(halves[:16]) == 2 and min(halves[:16]) == 2, "SCLK is not f/4"
    line = b.line(3)
    assert line[-1] == 1 and line.count(0) > 0, "CS not released after the transfer"


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("smp_dly", [2, 3, 4])  # 2..4 is the whole working window
def test_PERF02_controller_reads_at_f4_with_smp_dly(seed, mode, smp_dly):
    _b, tgt, host, tx, replies = _controller_run(seed, mode, 2.0, smp_dly)
    assert tgt.received == tx
    assert [(t, d) for _c, t, d in host.rx] == [(PushTag.DATA, r) for r in replies]


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("mode", MODES)
def test_PERF02_controller_reads_at_f10_without_smp_dly(seed, mode):
    _b, tgt, host, tx, replies = _controller_run(seed, mode, 5.0, 0)
    assert [(t, d) for _c, t, d in host.rx] == [(PushTag.DATA, r) for r in replies]


# ---------------------------------------------------------------------------
# chip = target (spi_target.asm): MISO 0, MOSI 1, SCLK 2, CS 3
# ---------------------------------------------------------------------------


def _target_run(seed, mode, half, frames, replies, mosi_setup=None, gap=40.0):
    rnd = random.Random(seed * 10 + mode)
    cpol, cpha = mode >> 1, mode & 1
    img, cfg = build("spi_target", None, {"cpol": cpol, "cpha": cpha})
    chip = Chip(img, cfg)
    chip.enable, chip.run = [True, False], True
    host = Host(chip, 0)
    host.send(replies)
    ctl = SpiController(cs=3, sclk=2, mosi=1, miso=0, cpol=cpol, cpha=cpha, half=half,
                        frames=frames, start=40 + rnd.random() * 10, phase=rnd.random(),
                        mosi_setup=mosi_setup, gap=gap)
    b = Bench(chip, [ctl], [host])
    b.step(int(ctl.end) + 40)
    return b, ctl, host


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("half,setup", [(5.0, None), (4.0, 0.5)])  # f/10; f/8 with 10 ns setup
def test_PERF03_target(seed, mode, half, setup):
    rnd = random.Random(seed)
    mosi = _rnd_bytes(rnd, 5)
    replies = _rnd_bytes(rnd, 5)
    b, ctl, host = _target_run(seed, mode, half, [mosi], replies, mosi_setup=setup)
    assert ctl.read[0] == replies
    words = [(t, d) for _c, t, d in host.rx]
    assert words[:5] == [(PushTag.DATA, d) for d in mosi]
    assert words[5][0] == PushTag.EOF, "no EOF after CS rise"
    assert ctl.miso_unstable(b) == [], "MISO changed around a sampling edge (VER-06)"


@pytest.mark.parametrize("seed", SEEDS)
def test_PERF03_target_two_transactions_and_underrun(seed):
    """Two transactions; the host supplies replies for the first only: the
    second is answered with the DEFAULT byte 0xFF (PULL.NB underrun)."""
    rnd = random.Random(seed)
    f1, f2 = _rnd_bytes(rnd, 3), _rnd_bytes(rnd, 2)
    replies = _rnd_bytes(rnd, 3)
    b, ctl, host = _target_run(seed, 0, 5.0, [f1, f2], replies, gap=60.0)
    assert ctl.read[0] == replies
    assert ctl.read[1] == [0xFF, 0xFF]
    data = [d for _c, t, d in host.rx if t == PushTag.DATA]
    assert data == f1 + f2
    assert sum(1 for _c, t, _d in host.rx if t == PushTag.EOF) == 2


@pytest.mark.parametrize("seed", SEEDS)
def test_PERF04_reply_bit7_at_cs_fall_plus_3(seed):
    """Mode 0 (the reference target; with CPHA = 1 the first bit belongs to the
    leading edge, not to CS). CS falls at the pad in cycle M (first low cycle):
    MISO is driven with the reply's bit 7 from M+3 (measured at the pad)."""
    rnd = random.Random(seed)
    reply = rnd.randrange(256)
    b, ctl, _host = _target_run(seed, 0, 5.0, [[0x00]], [reply])
    cs = b.line(3)
    M = next(i for i in range(1, len(cs)) if cs[i - 1] == 1 and cs[i] == 0) + b.c0
    first = next(c for c in range(M - 5, M + 10) if b.chip_oe[c - b.c0][0])
    assert first == M + 3, (M, first)
    assert b.chip_out[first - b.c0][0] == (reply >> 7) & 1
    assert ctl.read[0] == [reply]


# ---------------------------------------------------------------------------
# chip = monitor (spi_monitor.asm on both threads): CS 4, SCLK 5, MOSI 6, MISO 7
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("mode", MODES)
def test_monitor_both_directions(seed, mode):
    rnd = random.Random(seed * 10 + mode)
    cpol, cpha = mode >> 1, mode & 1
    mosi, miso = _rnd_bytes(rnd, 4), _rnd_bytes(rnd, 4)
    pads = {"cs_pad": 4, "sclk_pad": 5}
    img, cfg = build("spi_monitor", "spi_monitor", {"cpol": cpol, "cpha": cpha, **pads},
                     params0={"data_pad": 6}, params1={"data_pad": 7})
    chip = Chip(img, cfg)
    chip.enable, chip.run = [True, True], True
    h0, h1 = Host(chip, 0), Host(chip, 1)
    ctl = SpiController(cs=4, sclk=5, mosi=6, miso=7, cpol=cpol, cpha=cpha, half=5.0,
                        frames=[mosi], start=40, phase=rnd.random())
    tgt = SpiTarget(cs=4, sclk=5, mosi=6, miso=7, cpol=cpol, cpha=cpha, replies=list(miso),
                    t_co=1.0, phase=ctl.phase)
    b = Bench(chip, [ctl, tgt], [h0, h1])
    b.step(int(ctl.end) + 40)
    assert ctl.read[0] == miso, "precondition: the bus itself works"
    assert [d for _c, t, d in h0.rx if t == PushTag.DATA] == mosi
    assert [d for _c, t, d in h1.rx if t == PushTag.DATA] == miso
    assert [t for _c, t, _d in h0.rx][-1] == PushTag.EOF
    assert not any(b.chip_oe[i][p] for i in range(len(b.chip_oe)) for p in range(8)), \
        "the monitor drove a pin"


# ---------------------------------------------------------------------------
# PERF-13: command-dependent reply, no pre-queue (spi_target_cmd.asm)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
def test_PERF13_command_dependent_reply_at_f22(seed):
    rnd = random.Random(seed)
    img, cfg = build("spi_target_cmd", None)
    chip = Chip(img, cfg)
    table = [rnd.randrange(256) for _ in range(64)]
    for i, v in enumerate(table):
        chip.dmem[i] = v
    chip.enable, chip.run = [True, False], True
    host = Host(chip, 0)
    cmds = [rnd.randrange(64) for _ in range(4)]
    ctl = SpiController(cs=3, sclk=2, mosi=1, miso=0, cpol=0, cpha=0, half=11.0,
                        frames=[[c, 0x00] for c in cmds], start=30, gap=50.0,
                        phase=rnd.random())
    b = Bench(chip, [ctl], [host])
    b.step(int(ctl.end) + 30)
    assert [fr[1] for fr in ctl.read] == [table[c] for c in cmds]
    assert [d for _c, t, d in host.rx if t == PushTag.DATA] == cmds
    assert ctl.miso_unstable(b) == []
