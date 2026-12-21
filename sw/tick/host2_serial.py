"""PC side of the RP2350 bridge (sw/host/rp2350/tick_bridge.py): a host2
transport over the board's USB serial port.

    from tick.host2 import TickHost
    from tick.host2_serial import SerialTransport
    h = TickHost(SerialTransport.open("/dev/ttyACM0", clock_hz=50e6))

``open`` starts the bridge on the board through the MicroPython REPL (Ctrl-C,
then ``import tick_bridge; tick_bridge.serve(...)``) unless it already
answers. Needs pyserial (``pip install pyserial``).
"""

from __future__ import annotations

import time
from typing import Optional

BRIDGE_VERSION = "tick-bridge 1"


class BridgeError(IOError):
    pass


class LineLink:
    """The line protocol over any object with ``write(bytes)`` and
    ``readline() -> bytes`` (a pyserial port, or a test double)."""

    def __init__(self, port, timeout: float = 2.0) -> None:
        self.port = port
        self.timeout = timeout

    def request(self, line: str) -> str:
        self.port.write((line + "\n").encode())
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            raw = self.port.readline()
            if not raw:
                continue
            s = raw.decode(errors="replace").strip()
            if s.startswith("OK"):
                return s[2:].strip()
            if s.startswith("ER"):
                raise BridgeError(f"bridge: {s[2:].strip()} (request {line[:40]!r})")
            # anything else (REPL echo, banner) is skipped
        raise BridgeError(f"bridge: no answer to {line[:40]!r} within {self.timeout} s")


class SerialTransport:
    """host2 transport: one ``X`` line per SPI transaction."""

    def __init__(self, link: LineLink) -> None:
        self.link = link

    def xfer(self, tx: bytes) -> bytes:
        tx = bytes(tx)
        rx = bytes.fromhex(self.link.request("X " + tx.hex()))
        if len(rx) != len(tx):
            raise BridgeError(f"bridge returned {len(rx)} bytes for {len(tx)}")
        return rx

    def set_half_us(self, us: int) -> None:
        self.link.request(f"D {int(us)}")

    def clock(self, hz: float) -> int:
        return int(self.link.request(f"C {int(hz)}"))

    def reset(self) -> None:
        self.link.request("R")

    # -- opening -------------------------------------------------------------
    @classmethod
    def open(cls, device: str, clock_hz: Optional[float] = None,
             project: Optional[str] = "tt_um_larsnitschke_tick", half_us: int = 0,
             reset: bool = True, baud: int = 115200) -> "SerialTransport":
        import serial  # pyserial

        port = serial.Serial(device, baud, timeout=0.2)
        link = LineLink(port)
        tr = cls(link)
        if not tr._alive():
            tr._start(project, clock_hz, half_us, reset)
        else:
            if clock_hz:
                tr.clock(clock_hz)
            if reset:
                tr.reset()
            tr.set_half_us(half_us)
        return tr

    def _alive(self) -> bool:
        try:
            old, self.link.timeout = self.link.timeout, 0.5
            return self.link.request("P").startswith(BRIDGE_VERSION)
        except BridgeError:
            return False
        finally:
            self.link.timeout = old

    def _start(self, project, clock_hz, half_us, reset) -> None:
        port = self.link.port
        port.write(b"\r\x03\x03")             # stop whatever runs, back to the REPL
        time.sleep(0.3)
        port.reset_input_buffer()
        args = (f"project={project!r}, clock_hz={int(clock_hz) if clock_hz else None}, "
                f"half_us={int(half_us)}, reset={bool(reset)}")
        port.write(f"import tick_bridge; tick_bridge.serve({args})\r".encode())
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            s = port.readline().decode(errors="replace").strip()
            if s.startswith("READY"):
                if BRIDGE_VERSION not in s:
                    raise BridgeError(f"bridge version mismatch: {s!r}")
                return
            if "Error" in s or "Traceback" in s:
                raise BridgeError(f"starting the bridge failed: {s} "
                                  "(is tick_bridge.py on the board? mpremote cp "
                                  "sw/host/rp2350/tick_bridge.py :)")
        raise BridgeError("the bridge did not start (no READY within 10 s)")
