"""Gate 5: PERF-05, -11, -12 (I2C) and the I2C regressions at the pads of the
full RTL chip.

The G0-5 ISS tests (verification/model2/test_proto_i2c.py) are collected here
unchanged, with their `Chip` replaced by padchip.PadChip: the bus models see the
RTL's uio pads, and every host byte (and every DMEM access of the target tests)
goes over the SPI host link at SCLK = f_clk/8, with the ISS in lockstep
underneath. The I2C checks (never pull SCL while it is high, SDA timing against
DRV_DLY, arbitration, NACK handling) are the G0-5 ones.
"""

from __future__ import annotations

import pytest

import test_proto_i2c as _p
from padchip import PadChip
from test_proto_i2c import *  # noqa: F401,F403  (the tests themselves)


@pytest.fixture(autouse=True)
def _pads(monkeypatch):
    monkeypatch.setattr(_p, "Chip", PadChip)


@pytest.mark.parametrize("seed", _p.SEEDS)
def test_monitor_sees_everything(seed):
    """As the G0-5 test, plus time for the host link to pull the last event
    (a PULL transaction takes about 270 cycles at SCLK = f_clk/8)."""
    script, _ptr, _data = _p._script(seed)
    img, cfg = _p.build("i2c_monitor", None)
    chip = PadChip(img, cfg, seed=seed)
    chip.enable, chip.run = [True, False], True
    host = _p.Host(chip, 0)
    ctl = _p.I2cController(_p.SDA, _p.SCL, script, _p.FAST, seed=seed)
    tgt = _p.I2cTarget(_p.SDA, _p.SCL, _p.ADDR, mem=_p._dmem(seed), stretch=20)
    b = _p.Bench(chip, [ctl, tgt], [host], rise={_p.SDA: 15, _p.SCL: 15})
    _p._run_until_done(b, ctl, tail=200)
    want = []
    for e in _p.decode(b, _p.SDA, _p.SCL):
        if e.kind == "start":
            want.append((_p.PushTag.EVT, 1))
        elif e.kind == "stop":
            want.append((_p.PushTag.EVT, 2))
        else:
            want.append((_p.PushTag.DATA if e.ack else _p.PushTag.EOF, e.data))
    if len(host.rx) < len(want):
        b.run_until(lambda: len(host.rx) >= len(want), 4000)
    assert [(t, d) for _c, t, d in host.rx] == want
    assert not any(b.chip_oe[i][p] for i in range(len(b.chip_oe)) for p in range(8))
