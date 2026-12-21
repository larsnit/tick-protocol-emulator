"""Gate 5: the board path, end to end, against the full-chip RTL.

PC library (tick.host2) -> SerialTransport/LineLink (tick.host2_serial) ->
line protocol -> the board bridge's own code (sw/host/rp2350/tick_bridge.py:
Bridge, BitBangSpi) -> its Pin calls -> tk2_chip's ui[2:0] / uo[0] pins, ISS
in lockstep. Only machine.Pin and the USB serial port are stand-ins. Each Pin
write lets ``cycles_per_op`` chip clocks pass; a bit takes three writes, so
SCLK = f/(3 * cycles_per_op): f/9 by default, f/24 in the slow case.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tick import host2 as H
from tick.host2_serial import BridgeError, LineLink, SerialTransport
from tick.program2 import build
from bus.uart import decode_line

from hostlib.benches import BusChipBench
from hostlib.pinsim import chip_pins

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sw" / "host" / "rp2350"))
import tick_bridge  # noqa: E402


class FakeSerial:
    """A serial port whose far end is the bridge's line handler (plus REPL-like
    noise before the first answer, which LineLink must skip)."""

    def __init__(self, bridge, noise=(b">>> \r\n",)):
        self.bridge = bridge
        self.out = list(noise)

    def write(self, data: bytes) -> None:
        for line in data.decode().splitlines():
            r = self.bridge.handle(line)
            if r is not None:
                self.out.append((r + "\r\n").encode())

    def readline(self) -> bytes:
        return self.out.pop(0) if self.out else b""


def _stack(cycles_per_op=3):
    bench = BusChipBench()
    spi = tick_bridge.BitBangSpi(pin_class=chip_pins(bench, cycles_per_op))
    port = FakeSerial(tick_bridge.Bridge(spi))
    return bench, H.TickHost(SerialTransport(LineLink(port, timeout=0.5)))


@pytest.mark.parametrize("cycles_per_op", [3, 8])
def test_bridge_probe_and_errors(cycles_per_op):
    bench, h = _stack(cycles_per_op)
    assert h.probe() == H.ID_V2
    assert h.cfg_read(0, 8)[2] == 8                  # TX_FREE0
    tr = h._xfer.__self__
    with pytest.raises(BridgeError):
        tr.clock(1e6)                                # no TT SDK off the board
    assert tr.link.request("P") == "tick-bridge 1"


def test_board_path_uart_tx():
    bench, h = _stack()
    p = build("uart_tx", None, {"baud": 50e6 / 16})
    h.load(p.words, p.cfg_bytes(), enable=p.enable_mask())
    data = list(b"Tick v2!")
    h.send(0, data)
    bench.idle(16 * 10 * 10)
    frames = decode_line(bench.bus.line(0), 16.0)
    assert [f.data for f in frames] == data
    assert h.linkerr() == 0
