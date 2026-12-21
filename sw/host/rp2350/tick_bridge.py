"""Tick v2 host-link bridge for the RP2350 on the Tiny Tapeout demo board.

MicroPython. Copy this file to the board (``mpremote cp tick_bridge.py :``).

The bridge is deliberately dumb: it turns one text line from USB serial into
one SPI transaction on the chip's host-link pins and answers with the bytes
read on MISO. All command encoding and checking lives in the host library
(sw/tick/host2.py) on the PC, which is tested against the RTL and the model.

Pins (Tiny Tapeout RP2350 demo board, GPIO numbers as in the TT MicroPython
SDK ``ttboard/pins/gpio_map_dbv3.py``):
    ui_in[0] SCLK  = GPIO17     ui_in[1] MOSI = GPIO18
    ui_in[2] CS_n  = GPIO19     uo_out[0] MISO = GPIO33

SPI mode 0, MSB first (HL-01). The host sets MOSI, waits, samples MISO, then
raises SCLK: the chip changes MISO a few clock cycles after SCLK falls. The
chip oversamples SCLK with its own clock, so SCLK must stay below f_clk / 8:
bit-banged MicroPython gives a few hundred kHz at most, which is safe for a
project clock of 4 MHz or more. For slower project clocks set ``half_us``.

Line protocol (one line each way, ASCII, ``\\n``):
    P              -> OK tick-bridge 1
    X <hex bytes>  -> OK <hex bytes read>      (one CS_n-framed transaction)
    D <half_us>    -> OK                       (extra half-period delay)
    C <hz>         -> OK <hz>                  (project clock, needs the TT SDK)
    R              -> OK                       (reset pulse, needs the TT SDK)
    anything else  -> ER <reason>

Standalone use on the board, without a PC:
    import host2, tick_bridge
    h = host2.TickHost(tick_bridge.BitBangSpi())
    h.probe()
"""

import sys

try:
    import binascii
except ImportError:  # pragma: no cover
    import ubinascii as binascii

try:
    import time
    _sleep_us = time.sleep_us
except (ImportError, AttributeError):
    def _sleep_us(us):
        import time as _t
        _t.sleep(us / 1e6)

VERSION = "tick-bridge 1"
PINS_TT_RP2350 = {"sclk": 17, "mosi": 18, "cs_n": 19, "miso": 33}
DEFAULT_PROJECT = "tt_um_larsnitschke_tick"
MAX_LINE_BYTES = 1024


class BitBangSpi:
    """SPI mode 0 host on four GPIOs; ``xfer(tx) -> rx`` for one transaction."""

    def __init__(self, sclk=17, mosi=18, cs_n=19, miso=33, half_us=0, pin_class=None):
        if pin_class is None:
            import machine
            pin_class = machine.Pin
        P = pin_class
        self.cs_n = P(cs_n, P.OUT, value=1)
        self.sclk = P(sclk, P.OUT, value=0)
        self.mosi = P(mosi, P.OUT, value=0)
        self.miso = P(miso, P.IN)
        self.half_us = half_us

    def _wait(self):
        if self.half_us:
            _sleep_us(self.half_us)

    def xfer(self, tx):
        sclk, mosi, miso, wait = self.sclk, self.mosi, self.miso, self._wait
        rx = bytearray(len(tx))
        sclk.value(0)
        self.cs_n.value(0)
        wait()
        wait()
        for i in range(len(tx)):
            b = tx[i]
            r = 0
            for k in range(7, -1, -1):
                mosi.value((b >> k) & 1)
                wait()
                r = (r << 1) | miso.value()     # sample just before the rising edge
                sclk.value(1)
                wait()
                sclk.value(0)
            rx[i] = r
        wait()
        wait()
        mosi.value(0)
        self.cs_n.value(1)
        wait()
        wait()
        return bytes(rx)


class Board:
    """Project selection, clock and reset through the TT MicroPython SDK, if
    it is there (it is on the demo board's stock firmware)."""

    def __init__(self, project=DEFAULT_PROJECT):
        from ttboard.demoboard import DemoBoard
        from ttboard.mode import RPMode
        self.tt = DemoBoard.get()
        if project:
            getattr(self.tt.shuttle, project).enable()
        self.tt.mode = RPMode.ASIC_RP_CONTROL

    def clock(self, hz):
        self.tt.clock_project_PWM(int(hz))
        return int(hz)

    def reset(self):
        self.tt.reset_project(True)
        _sleep_us(1000)
        self.tt.reset_project(False)


class Bridge:
    def __init__(self, spi, board=None):
        self.spi = spi
        self.board = board

    def handle(self, line):
        line = line.strip()
        if not line:
            return None
        op, _, arg = line.partition(" ")
        op = op.upper()
        try:
            if op == "P":
                return "OK " + VERSION
            if op == "X":
                arg = arg.strip()
                if len(arg) % 2 or len(arg) // 2 > MAX_LINE_BYTES:
                    return "ER bad length"
                tx = binascii.unhexlify(arg)
                return "OK " + binascii.hexlify(self.spi.xfer(tx)).decode()
            if op == "D":
                self.spi.half_us = int(arg)
                return "OK"
            if op == "C":
                if self.board is None:
                    return "ER no TT SDK"
                return "OK %d" % self.board.clock(float(arg))
            if op == "R":
                if self.board is None:
                    return "ER no TT SDK"
                self.board.reset()
                return "OK"
            return "ER unknown command"
        except Exception as e:  # noqa: BLE001 - report, keep serving
            return "ER %s" % (e,)


def serve(project=DEFAULT_PROJECT, clock_hz=None, half_us=0, pins=None, reset=True):
    """Set up the board and answer lines on USB serial until Ctrl-C."""
    board = None
    try:
        board = Board(project)
    except ImportError:
        pass
    if board is not None:
        if clock_hz:
            board.clock(clock_hz)
        if reset:
            board.reset()
    p = pins or PINS_TT_RP2350
    bridge = Bridge(BitBangSpi(p["sclk"], p["mosi"], p["cs_n"], p["miso"], half_us), board)
    sys.stdout.write("READY " + VERSION + "\n")
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        out = bridge.handle(line)
        if out is not None:
            sys.stdout.write(out + "\n")
