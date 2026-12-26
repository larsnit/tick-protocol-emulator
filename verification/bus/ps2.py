"""PS/2 device and host models (times in clock cycles; ``us`` = cycles per us).

Written from the public protocol description (Chapweske, "The PS/2
Mouse/Keyboard Protocol"), not from the chip programs:
  * open-drain CLK and DATA; the device always makes the clock, 10..16.7 kHz;
  * frame: start 0, d0..d7, odd parity, stop 1;
  * device to host: DATA changes while CLK is high, >= 5 us after its rise and
    >= 5 us before its fall; the host reads on the fall;
  * host to device: CLK held low >= 100 us, DATA low, CLK released; the device
    starts clocking within 15 ms; DATA changes while CLK is low and is read on
    the rise; the device then pulls DATA low for an 11th clock (acknowledge);
  * CLK held low by the host before the 11th clock: the device gives up and
    sends the byte again later.
"""

from __future__ import annotations

from dataclasses import dataclass, field


def frame_bits(b: int, bad_parity: bool = False, bad_stop: bool = False) -> list[int]:
    d = [(b >> i) & 1 for i in range(8)]
    return [0, *d, (1 - sum(d) % 2) ^ int(bad_parity), int(not bad_stop)]


@dataclass
class Ps2Device:
    """Keyboard. ``script``: (bits, n_clocks) frames; n_clocks < 11 = dies early."""

    clk: int
    data: int
    us: float
    half_us: float = 40.0
    script: list = field(default_factory=list)
    start_us: float = 200.0
    gap_us: float = 300.0
    respond_us: float = 1000.0  # delay before it answers a request to send
    ack: bool = True
    commands: list = field(default_factory=list)  # (bits seen, released DATA at stop)
    problems: list = field(default_factory=list)
    sent: int = 0
    restarts: int = 0
    _pull: dict = field(default_factory=dict)
    _gen: object = None
    _lv: tuple = (1, 1)
    _c: int = 0
    _clk_low_since: int | None = None
    inhibits: list = field(default_factory=list)

    def drive(self, c):
        return {p: 0 for p, v in self._pull.items() if v}

    def observe(self, c, level, out, oe):
        self._c = c
        clk, dat = level[self.clk], level[self.data]
        if oe[self.clk] and out[self.clk] == 1 or oe[self.data] and out[self.data] == 1:
            self.problems.append((c, "chip drives an open-drain line high"))
        if clk == 0 and not self._pull.get(self.clk) and self._clk_low_since is None:
            self._clk_low_since = c
        if clk == 1 and self._clk_low_since is not None:
            if c - self._clk_low_since > 2:  # shorter: the line rising after our own pull
                self.inhibits.append((c - self._clk_low_since) / self.us)
            self._clk_low_since = None
        self._lv = (clk, dat)
        if self._gen is None:
            self._gen = self._run()
        next(self._gen)

    def _w(self, us):
        end = self._c + us * self.us
        while self._c + 1 < end:
            yield
        yield

    def _run(self):
        yield from self._w(self.start_us)
        while True:
            clk, dat = self._lv
            if clk and not dat:
                yield from self._w(self.respond_us)
                yield from self._receive()
            elif clk and self.script:
                ok = yield from self._send(*self.script[0])
                if ok:
                    self.script.pop(0)
                    self.sent += 1
                    yield from self._w(self.gap_us)
                else:
                    self.restarts += 1
                    yield from self._w(50)
            else:
                yield

    def _send(self, bits, n):
        h = self.half_us
        for i in range(n):
            if not self._lv[0]:  # inhibited
                self._pull = {}
                return False
            self._pull[self.data] = 1 - bits[i]
            yield from self._w(h / 2)
            if not self._lv[0]:
                self._pull = {}
                return False
            self._pull[self.clk] = 1
            yield from self._w(h)
            self._pull[self.clk] = 0
            yield from self._w(h / 2)
        self._pull = {}
        return True

    def _receive(self):
        h, got = self.half_us, []
        for _ in range(10):  # d0..d7, parity, stop
            self._pull[self.clk] = 1
            yield from self._w(h)
            before = self._lv[1]
            self._pull[self.clk] = 0
            yield from self._w(5)
            got.append(self._lv[1])
            if got[-1] != before:
                self.problems.append((self._c, "DATA changed around the CLK rise"))
            yield from self._w(h - 5)
            if self._lv[1] != got[-1]:
                self.problems.append((self._c, "DATA changed while CLK was high"))
        if self.ack:
            self._pull[self.data] = 1
        yield from self._w(5)
        self._pull[self.clk] = 1
        yield from self._w(h)
        self._pull = {}
        self.commands.append(got)
        yield from self._w(60)


@dataclass
class Ps2Host:
    """PC. ``script``: ("send", byte), ("inhibit", after_fall_n, us), ("wait", us)."""

    clk: int
    data: int
    us: float
    script: list = field(default_factory=list)
    bad_parity: bool = False
    received: list = field(default_factory=list)  # raw 11-bit frames
    acks: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    lat_us: float = 2.0  # reaction to a CLK fall
    _pull: dict = field(default_factory=dict)
    _p: tuple = (1, 1)
    _bits: list = field(default_factory=list)
    _c: int = 0
    _rise: int = -10**9
    _fall: int = -10**9
    _dchg: int = -10**9
    _gen: object = None
    _fell: bool = False
    _tx: bool = False
    _nfall: int = 0
    periods: list = field(default_factory=list)

    def drive(self, c):
        return {p: 0 for p, v in self._pull.items() if v}

    def observe(self, c, level, out, oe):
        self._c = c
        clk, dat = level[self.clk], level[self.data]
        if oe[self.clk] and out[self.clk] == 1 or oe[self.data] and out[self.data] == 1:
            self.problems.append((c, "chip drives an open-drain line high"))
        self._fell = self._p[0] == 1 and clk == 0 and not self._pull.get(self.clk)
        mine = bool(self._pull) and any(self._pull.values())
        if dat != self._p[1]:
            self._dchg = c
            if not self._tx and not mine:
                if clk == 0 and self._bits:
                    self.problems.append((c, "device changed DATA while CLK was low"))
                if self._bits and c - self._rise < 5 * self.us:
                    self.problems.append((c, "DATA changed < 5 us after CLK rose"))
        if self._p[0] == 0 and clk == 1:
            self._rise = c
        if self._fell:
            if c - self._fall < 200 * self.us:
                self.periods.append((c - self._fall) / self.us)
            self._fall = c
            self._nfall += 1
            if not self._tx:
                if c - self._dchg < 5 * self.us:
                    self.problems.append((c, "DATA setup < 5 us"))
                self._bits.append(dat)
                if len(self._bits) == 11:
                    self.received.append(self._bits)
                    self._bits = []
        self._p = (clk, dat)
        if self._gen is None:
            self._gen = self._run()
        next(self._gen)

    def _w(self, us):
        end = self._c + us * self.us
        while self._c + 1 < end:
            yield
        yield

    def _fallwait(self, limit_us=15000):
        end = self._c + limit_us * self.us
        while True:
            yield
            if self._fell:
                return True
            if self._c > end:
                self.problems.append((self._c, "device did not clock"))
                return False

    def _run(self):
        for s in self.script:
            if s[0] == "wait":
                yield from self._w(s[1])
            elif s[0] == "inhibit":
                for _ in range(s[1]):
                    yield from self._fallwait(10**6)
                while not self._p[0]:
                    yield
                yield from self._w(3)
                self._pull[self.clk] = 1
                self._bits = []
                yield from self._w(s[2])
                self._pull = {}
            else:
                self._pull[self.clk] = 1
                self._bits = []
                self._tx = True
                yield from self._w(110)
                self._pull[self.data] = 1
                yield from self._w(5)
                self._pull[self.clk] = 0
                bits = frame_bits(s[1], self.bad_parity)[1:]
                for b in bits:
                    if not (yield from self._fallwait()):
                        self._pull = {}
                        break
                    yield from self._w(self.lat_us)
                    self._pull[self.data] = 1 - b
                else:
                    yield from self._fallwait()
                    self.acks.append(self._p[1] == 0)
                    yield from self._w(100)
                self._tx = False
        while True:
            yield
