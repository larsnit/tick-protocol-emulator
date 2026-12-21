"""Gate 5: PERF-06 and PERF-10 at the pads of the full RTL chip.

The chip is `tk2_chip` seen only at its pins (padchip.PadChip): the UART line
is the RTL's uio pad 0 (TX, thread 0) and uio pad 4 (RX, thread 1), and every
FIFO byte goes over the SPI host link at SCLK = f_clk/8. The ISS runs in
lockstep underneath and is compared every cycle. Random phase on every
external edge, three seeds.

PERF-06 has two parts and they are tested separately:
* on the chip, baud up to f_clk/16, full duplex: bursts of FIFO_DEPTH (8)
  bytes each way (the host link alone cannot carry f_clk/16 both ways);
* sustained through the host link up to about 2 Mbaud (f_clk/25 at 50 MHz):
  long streams both ways, no gap in TX, nothing lost in RX.
"""

from __future__ import annotations

import random

import pytest

from tick.isa import PushTag

from progs import F_CLK, build
from verification.bus.harness import Bench, Host
from verification.bus.uart import UartSender, decode_line

from padchip import PadChip
from test_proto_uart import L_IN_FILTERED, _sample_offsets  # noqa: F401

SEEDS = [11, 22, 33]
TX_PAD, RX_PAD = 0, 4



def _bench(baud, sender=None, preload=(), stream=(), with_tx=True, with_rx=True, seed=1):
    img, cfg = build("uart_tx" if with_tx else None, "uart_rx" if with_rx else None,
                     {"baud": baud})
    chip = PadChip(img, cfg, seed=seed)
    if preload:
        chip.preload(0, list(preload))
    chip.enable = [with_tx, with_rx]
    chip.run = True
    h0, h1 = Host(chip, 0), Host(chip, 1)
    h0.send(list(stream))
    b = Bench(chip, [sender] if sender else [], [h0, h1])
    return b, h0, h1


def _sender(seed, per, items, err=0.0, start=40.0):
    rnd = random.Random(seed)
    return UartSender(RX_PAD, per * (1 + err), items, start=start + rnd.random() * per,
                      phase=rnd.random())


def _drain(b, h, n, limit=4000):
    """Let the host link pull the last bytes (a PULL transaction takes about
    270 cycles at SCLK = f_clk/8)."""
    if len(h.rx) < n:
        b.run_until(lambda: len(h.rx) >= n, limit)


def _rx(h):
    return [(tag, data) for _c, tag, data in h.rx]


def _check_tx(b, div, want, back_to_back_from=0):
    frames = decode_line(b.line(TX_PAD), div)
    assert [f.data for f in frames] == want
    assert all(f.framing_ok for f in frames)
    assert max(f.max_dev for f in frames) <= 1.0, "a bit edge is more than 1 cycle off"
    starts = [f.start for f in frames]
    gaps = [c - a for a, c in zip(starts, starts[1:])][back_to_back_from:]
    assert all(abs(g - 10 * div) <= 1 for g in gaps), ("gap in a back-to-back stream", gaps)
    assert not b.chip.lanes[0].miss, "MISS in a sustained stream"
    return frames


# -- on the chip: f_clk/16, FIFO-depth bursts ------------------------------------------

@pytest.mark.parametrize("seed", SEEDS)
def test_PERF06_chip_tx_burst_f16(seed):
    rnd = random.Random(seed)
    data = [rnd.randrange(256) for _ in range(8)]
    b, _, _ = _bench(F_CLK / 16, preload=data, with_rx=False, seed=seed)
    b.step(16 * 10 * 10)
    _check_tx(b, 16.0, data)


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("err", [-0.03, 0.0, 0.03])
def test_PERF06_chip_rx_burst_f16(seed, err):
    rnd = random.Random(seed)
    data = [rnd.randrange(256) for _ in range(8)]
    b, _, h1 = _bench(F_CLK / 16, _sender(seed, 16.0, data, err), with_tx=False, seed=seed)
    b.step(16 * 10 * 12)
    _drain(b, h1, len(data))
    assert _rx(h1) == [(PushTag.DATA, d) for d in data]


@pytest.mark.parametrize("seed", SEEDS)
def test_PERF06_chip_full_duplex_burst_f16(seed):
    rnd = random.Random(seed)
    tx = [rnd.randrange(256) for _ in range(8)]
    rx = [rnd.randrange(256) for _ in range(8)]
    b, _, h1 = _bench(F_CLK / 16, _sender(seed, 16.0, rx, 0.02), preload=tx, seed=seed)
    b.step(16 * 10 * 12)
    _check_tx(b, 16.0, tx)
    _drain(b, h1, len(rx))
    assert _rx(h1) == [(PushTag.DATA, d) for d in rx]


# -- through the host link: 2 Mbaud sustained --------------------------------------------

N_STREAM = 40


@pytest.mark.parametrize("seed", SEEDS)
def test_PERF06_link_tx_sustained_2mbaud(seed):
    rnd = random.Random(seed)
    data = [rnd.randrange(256) for _ in range(N_STREAM)]
    b, _, _ = _bench(2e6, preload=data[:8], stream=data[8:], with_rx=False, seed=seed)
    b.step(25 * 10 * (N_STREAM + 2))
    _check_tx(b, 25.0, data)


@pytest.mark.parametrize("seed", SEEDS)
def test_PERF06_link_rx_sustained_2mbaud(seed):
    rnd = random.Random(seed)
    data = [rnd.randrange(256) for _ in range(N_STREAM)]
    b, _, h1 = _bench(2e6, _sender(seed, 25.0, data, 0.02), with_tx=False, seed=seed)
    b.step(25 * 10 * (N_STREAM + 3))
    _drain(b, h1, len(data))
    assert _rx(h1) == [(PushTag.DATA, d) for d in data]


@pytest.mark.parametrize("seed", SEEDS)
def test_PERF06_link_full_duplex_sustained_2mbaud(seed):
    rnd = random.Random(seed)
    tx = [rnd.randrange(256) for _ in range(N_STREAM)]
    rx = [rnd.randrange(256) for _ in range(N_STREAM)]
    b, _, h1 = _bench(2e6, _sender(seed, 25.0, rx, -0.02), preload=tx[:8], stream=tx[8:],
                      seed=seed)
    b.step(25 * 10 * (N_STREAM + 3))
    _check_tx(b, 25.0, tx)
    _drain(b, h1, len(rx))
    assert _rx(h1) == [(PushTag.DATA, d) for d in rx]


# -- PERF-10: RX sampling grid at the pads -------------------------------------------------

@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("per", [12.0, 13.0, 16.0])
@pytest.mark.parametrize("err", [-0.03, 0.03])
def test_PERF10_rx_sampled_on_nominal_grid(seed, per, err):
    rnd = random.Random(seed)
    data = [rnd.randrange(256) for _ in range(6)]
    snd = _sender(seed, per, data, err)
    b, _, h1 = _bench(F_CLK / per, snd, with_tx=False, seed=seed)
    b.step(int(per * 10 * 9))
    _drain(b, h1, len(data))
    assert _rx(h1) == [(PushTag.DATA, d) for d in data]
    offs = _sample_offsets(b, snd, per, grid="nominal")
    worst = max(abs(x) for fr in offs for x in fr)
    assert worst <= 1.0, (per, worst, offs)
