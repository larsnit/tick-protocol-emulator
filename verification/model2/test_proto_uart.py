"""G0-5: UART protocol tests (PERF-06, PERF-10, VER-10) and the v1 RX regression.

The chip is driven only through Chip.step(pad_in) and the host-link calls; the
line is resolved by verification/bus. Programs and configuration come from
sw/programs/v2/uart_tx.asm (thread 0, TX on pad 0) and uart_rx.asm (thread 1,
RX on pad 4). Every external edge has a random phase against clk; three fixed
seeds per test.
"""

from __future__ import annotations

import random

import pytest

from tick.isa import PushTag
from tick.iss2 import Chip

from progs import F_CLK, build
from verification.bus.harness import Bench, Host
from verification.bus.uart import UartSender, decode_line

SEEDS = [11, 22, 33]
TX_PAD, RX_PAD = 0, 4
L_IN_FILTERED = 3  # §2: L_IN = 2, +1 with the glitch filter (RX has it on)


def _bench(baud, sender=None, tx_bytes=(), with_tx=True, with_rx=True):
    img, cfg = build("uart_tx" if with_tx else None, "uart_rx" if with_rx else None,
                     {"baud": baud})
    chip = Chip(img, cfg)
    chip.enable = [with_tx, with_rx]
    chip.run = True
    h0, h1 = Host(chip, 0), Host(chip, 1)
    h0.send(list(tx_bytes))
    b = Bench(chip, [sender] if sender else [], [h0, h1])
    return b, h0, h1


def _rx_words(h):
    return [(tag, data) for _c, tag, data in h.rx]


def _sender(seed, per, items, err=0.0, start=40.0):
    rnd = random.Random(seed)
    return UartSender(RX_PAD, per * (1 + err), items, start=start + rnd.random() * per,
                      phase=rnd.random())


def _ticks(chip, t):
    return [tr["cycle"] for tr in chip.trace if tr["tick"][t]]


# ---------------------------------------------------------------------------
# TX
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("div", [16.0, 25.0])  # f/16 on the chip; 2 Mbaud = f/25
def test_PERF06_tx_back_to_back(seed, div):
    rnd = random.Random(seed)
    data = [rnd.randrange(256) for _ in range(24)]
    b, h0, _ = _bench(F_CLK / div, tx_bytes=data, with_rx=False)
    b.step(int(div * 10 * (len(data) + 3)))
    frames = decode_line(b.line(TX_PAD), div)
    assert [f.data for f in frames] == data
    assert all(f.framing_ok for f in frames)
    assert max(f.max_dev for f in frames) <= 1.0, "a bit edge is more than 1 cycle off"
    starts = [f.start for f in frames]
    for a, c in zip(starts, starts[1:]):
        assert abs((c - a) - 10 * div) <= 1, ("gap between back-to-back frames", a, c)
    assert not b.chip.lanes[0].miss, "MISS in a sustained stream"


# ---------------------------------------------------------------------------
# RX
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("err", [-0.03, 0.0, 0.03])
def test_PERF06_rx_sender_off_baud_back_to_back(seed, err):
    per = 16.0
    rnd = random.Random(seed)
    data = [rnd.randrange(256) for _ in range(12)]
    b, _, h1 = _bench(F_CLK / per, _sender(seed, per, data, err), with_tx=False)
    b.step(int(per * 10 * (len(data) + 4)))
    assert _rx_words(h1) == [(PushTag.DATA, d) for d in data]


@pytest.mark.parametrize("seed", SEEDS)
def test_PERF06_full_duplex(seed):
    per = 16.0
    rnd = random.Random(seed)
    tx = [rnd.randrange(256) for _ in range(16)]
    rx = [rnd.randrange(256) for _ in range(16)]
    b, _, h1 = _bench(F_CLK / per, _sender(seed, per, rx, 0.02), tx_bytes=tx)
    b.step(int(per * 10 * 20))
    assert [f.data for f in decode_line(b.line(TX_PAD), per)] == tx
    assert _rx_words(h1) == [(PushTag.DATA, d) for d in rx]


@pytest.mark.parametrize("seed", SEEDS)
def test_rx_framing_error_then_recovers(seed):
    per = 16.0
    items = [0x11, ("ferr", 0x5A), ("gap", 1), 0x22, 0x33]
    b, _, h1 = _bench(F_CLK / per, _sender(seed, per, items), with_tx=False)
    b.step(int(per * 10 * 8))
    assert _rx_words(h1) == [(PushTag.DATA, 0x11), (PushTag.ERR, 0x5A),
                             (PushTag.DATA, 0x22), (PushTag.DATA, 0x33)]


@pytest.mark.parametrize("seed", SEEDS)
def test_rx_break_gives_one_error(seed):
    per = 16.0
    items = [0x41, ("break", 30), ("gap", 2), 0x42]
    b, _, h1 = _bench(F_CLK / per, _sender(seed, per, items), with_tx=False)
    b.step(int(per * 10 * 9))
    assert _rx_words(h1) == [(PushTag.DATA, 0x41), (PushTag.ERR, 0x00), (PushTag.DATA, 0x42)]


def _sample_offsets(b, sender, per, grid="sender"):
    """For each sent data frame: offsets (cycles) of the chip's sample instants
    from the bit middles. A tick in cycle T samples the visible level, which is
    the pad level of cycle T - L_IN; pad cycle c is sender time c + phase.
    grid "sender": the sender's own bit middles; "nominal" (PERF-10, req 0.2.8):
    start edge + (k + 1/2) * PER, the receiver's own error."""
    ticks = _ticks(b.chip, 1)
    out = []
    for fr in sender.frames:
        if fr.kind != "data":
            continue
        tk = [T for T in ticks if fr.start < T - L_IN_FILTERED + sender.phase < fr.start + 10 * fr.bit]
        assert len(tk) == 10, (fr, tk)
        mid = fr.mid if grid == "sender" else (lambda k, fr=fr: fr.start + (k + 0.5) * per)
        out.append([(T - L_IN_FILTERED + sender.phase) - mid(k) for k, T in enumerate(tk)])
    return out


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("per", [12.0, 13.0, 16.0])
@pytest.mark.parametrize("err", [-0.03, 0.0, 0.03])
def test_PERF10_rx_back_to_back_sampled_mid_bit(seed, per, err):
    """req 0.2.8: every sample within +-1 cycle of start edge + (k + 1/2) * PER,
    for senders up to +-3 % off baud, back-to-back frames."""
    rnd = random.Random(seed)
    data = [rnd.randrange(256) for _ in range(6)]
    snd = _sender(seed, per, data, err)
    b, _, h1 = _bench(F_CLK / per, snd, with_tx=False)
    b.step(int(per * 10 * 9))
    assert _rx_words(h1) == [(PushTag.DATA, d) for d in data]
    offs = _sample_offsets(b, snd, per, grid="nominal")
    worst = max(abs(x) for fr in offs for x in fr)
    assert worst <= 1.0, (per, worst, offs)


# ---------------------------------------------------------------------------
# v1 bug regression (PDF appendix A.1)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
def test_regress_A11_uart_rx_back_to_back_sampled_mid_bit(seed):
    """PER = 64, sender 2 % slow, back-to-back frames: frames 2 and 3 are
    re-synchronised on their own start edge, so their start-bit sample is
    within +-1 cycle of mid-bit; data bits drift by at most the baud error."""
    per = 64.0
    err = 0.02
    data = [0xA5, 0x3C, 0x96]
    snd = _sender(seed, per, data, err)
    b, _, h1 = _bench(F_CLK / per, snd, with_tx=False)
    b.step(int(per * 10 * 5))
    assert _rx_words(h1) == [(PushTag.DATA, d) for d in data]
    offs = _sample_offsets(b, snd, per)
    for fr in offs[1:3]:
        assert abs(fr[0]) <= 1.0, fr
        for k, x in enumerate(fr):
            assert abs(x) <= 1.0 + k * per * err + 1e-9, (k, x)
