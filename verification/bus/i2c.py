"""I2C (UM10204): controller and target models on open-drain SDA/SCL, plus
spec checkers over the resolved bus.

Bus rules used (UM10204 §3.1): SDA may change only while SCL is low, except
START (SDA falls while SCL is high) and STOP (SDA rises while SCL is high).
Data is valid while SCL is high. A target may stretch the clock by holding SCL
low; it may only start doing so while SCL is already low (a target never pulls
SCL low while SCL is high). The receiver acknowledges by pulling SDA low during
the ninth clock; a released SDA there is a NACK. A controller that drives SDA
high but reads it low has lost arbitration.

The models are cycle-stepped coroutines. Every wait gets a seeded jitter of
0 or 1 cycle, so edges land at random phase against the chip clock. Lines are
open drain: a model only ever pulls to 0. Rise time is set on the Bench.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Iterator, Optional, Union

Wait = Union[int, str]  # n cycles, or "scl_high"


@dataclass(frozen=True)
class Timing:
    """Minimum bus timing in cycles of 20 ns (UM10204 table 10)."""

    low: int
    high: int
    su_dat: int
    hd_dat: int
    su_sta: int
    hd_sta: int
    su_sto: int
    buf: int


FAST = Timing(low=65, high=30, su_dat=5, hd_dat=1, su_sta=30, hd_sta=30, su_sto=30, buf=65)
FAST_PLUS = Timing(low=25, high=13, su_dat=3, hd_dat=1, su_sta=13, hd_sta=13, su_sto=13, buf=25)


class _Model:
    sda: int
    scl: int

    def __init__(self) -> None:
        self.pull = {self.sda: False, self.scl: False}
        self.level = [1] * 8
        self._gen: Optional[Iterator[Wait]] = None
        self._wait: Wait = 0

    def drive(self, c: int) -> dict[int, int]:
        return {p: 0 for p, on in self.pull.items() if on}

    def _advance(self) -> None:
        while self._gen is not None:
            if self._wait == "scl_high":
                if self.level[self.scl] != 1:
                    return
            elif isinstance(self._wait, int) and self._wait > 0:
                self._wait -= 1
                if self._wait > 0:
                    return
            try:
                self._wait = next(self._gen)
            except StopIteration:
                self._gen = None
                return
            if self._wait == 0:
                continue
            return


class I2cController(_Model):
    """Runs ``script``: a list of ("start",), ("rstart",), ("stop",),
    ("write", byte) -> appends ACK bool to ``acks``, ("read", ack: bool) ->
    appends the byte to ``reads``, ("idle", cycles)."""

    def __init__(self, sda: int, scl: int, script: list[tuple], timing: Timing = FAST,
                 seed: int = 0, start_at: int = 30):
        self.sda, self.scl = sda, scl
        super().__init__()
        self.t = timing
        self.rnd = random.Random(seed)
        self.acks: list[bool] = []
        self.reads: list[int] = []
        self.done = False
        self._gen = self._run(script, start_at)
        self._wait = 1

    def _j(self, n: int) -> int:
        return max(1, n + self.rnd.randrange(2))

    def observe(self, c, level, out, oe) -> None:
        self.level = level
        self._advance()

    def _run(self, script, start_at) -> Iterator[Wait]:
        yield start_at
        for op in script:
            yield from getattr(self, "_" + op[0])(*op[1:])
        self.done = True

    def _idle(self, n):
        yield n

    def _start(self):
        self.pull[self.sda] = True
        yield self._j(self.t.hd_sta)
        self.pull[self.scl] = True
        yield self._j(self.t.hd_dat)

    def _rstart(self):
        self.pull[self.sda] = False  # SCL is low here
        yield self._j(self.t.low)
        self.pull[self.scl] = False
        yield "scl_high"
        yield self._j(self.t.su_sta)
        self.pull[self.sda] = True
        yield self._j(self.t.hd_sta)
        self.pull[self.scl] = True
        yield self._j(self.t.hd_dat)

    def _stop(self):
        self.pull[self.sda] = True
        yield self._j(self.t.low)
        self.pull[self.scl] = False
        yield "scl_high"
        yield self._j(self.t.su_sto)
        self.pull[self.sda] = False
        yield self._j(self.t.buf)

    def _bit(self, value: int, out: list):
        """SCL is low and SDA was just allowed to change: set SDA, clock one bit,
        sample SDA at the end of the high time, pull SCL low again."""
        self.pull[self.sda] = value == 0
        yield self._j(self.t.low)
        self.pull[self.scl] = False
        yield "scl_high"
        yield self._j(self.t.high)
        out.append(self.level[self.sda])
        self.pull[self.scl] = True
        yield self._j(self.t.hd_dat)

    def _write(self, byte):
        got: list[int] = []
        for i in range(8):
            yield from self._bit((byte >> (7 - i)) & 1, got)
        ack: list[int] = []
        yield from self._bit(1, ack)
        self.acks.append(ack[0] == 0)

    def _read(self, ack):
        got: list[int] = []
        for _ in range(8):
            yield from self._bit(1, got)
        self.reads.append(sum(b << (7 - i) for i, b in enumerate(got)))
        yield from self._bit(0 if ack else 1, [])
        self.pull[self.sda] = False


class I2cTarget(_Model):
    """A register target at ``addr`` (7 bit). Write: first byte = pointer, then
    data into ``mem``. Read: data from ``mem`` at the pointer. ACKs ``t_ack``
    cycles after SCL falls (late ACK); holds SCL low for ``stretch`` cycles after
    the fall that ends each ninth clock (stretching); NACKs writes beyond
    ``nack_after`` data bytes."""

    def __init__(self, sda: int, scl: int, addr: int, mem: Optional[list[int]] = None,
                 t_ack: int = 10, t_co: int = 10, stretch: int = 0,
                 nack_after: Optional[int] = None):
        self.sda, self.scl = sda, scl
        super().__init__()
        self.addr = addr
        self.mem = mem if mem is not None else [0] * 256
        self.t_ack, self.t_co, self.stretch = t_ack, t_co, stretch
        self.nack_after = nack_after
        self.written: list[int] = []
        self.events: list[str] = []
        self._prev = [1] * 8
        self._state = "idle"
        self._bits = 0
        self._sh = 0
        self._ptr = 0
        self._first = True
        self._read = False
        self._timers: list[tuple[int, str]] = []
        self._c = 0
        self._send: Optional[int] = None

    def _at(self, delay: int, what: str) -> None:
        self._timers.append((self._c + delay, what))

    def observe(self, c, level, out, oe) -> None:
        self._c = c
        self.level = level
        for t, what in [x for x in self._timers if x[0] <= c]:
            self._timers.remove((t, what))
            self._do(what)
        sda, scl = level[self.sda], level[self.scl]
        psda, pscl = self._prev[self.sda], self._prev[self.scl]
        if scl == 1 and pscl == 1 and psda == 1 and sda == 0:
            self.events.append("start")
            self._state, self._bits, self._sh, self._first = "addr", 0, 0, True
            self.pull[self.sda] = False
        elif scl == 1 and pscl == 1 and psda == 0 and sda == 1:
            self.events.append("stop")
            self._state = "idle"
            self.pull[self.sda] = False
        elif pscl == 0 and scl == 1 and self._state in ("addr", "rx", "ack_in"):
            if self._state == "ack_in":
                self._state = "tx" if sda == 0 else "idle"  # ACK: next byte; NACK: done
                self._bits = 0
                if sda == 0:
                    self._load()
            else:
                self._sh = ((self._sh << 1) | sda) & 0xFF
                self._bits += 1
        elif pscl == 1 and scl == 0:
            self._fall()
        self._prev = list(level)

    def _fall(self) -> None:
        st = self._state
        if st in ("addr", "rx") and self._bits == 8:
            self._byte_in(self._sh)
        elif st == "ack_out":
            self._at(self.t_co, "release_sda")
            if self.stretch:
                self.pull[self.scl] = True
                self._at(self.stretch, "release_scl")
            if self._read:
                self._state = "tx"
                self._bits = 0
                self._load()
                self._at(self.t_co + 1, "send_bit")
            else:
                self._state = "rx"
                self._bits, self._sh = 0, 0
        elif st == "tx":
            if self._bits < 8:
                self._at(self.t_co, "send_bit")
            else:
                self._at(self.t_co, "release_sda")
                self._state = "ack_in"
        elif st == "ack_in":
            pass

    def _load(self) -> None:
        self._send = self.mem[self._ptr % len(self.mem)]
        self._ptr += 1

    def _byte_in(self, b: int) -> None:
        if self._state == "addr":
            if (b >> 1) != self.addr:
                self._state = "idle"
                return
            self._read = bool(b & 1)
            ack = True
        else:
            if self._first:
                self._ptr = b
                self._first = False
            else:
                self.written.append(b)
                self.mem[self._ptr % len(self.mem)] = b
                self._ptr += 1
            ack = self.nack_after is None or len(self.written) <= self.nack_after
        if ack:
            self._at(self.t_ack, "ack")
            self._state = "ack_out"
        else:
            self._state = "idle"

    def _do(self, what: str) -> None:
        if what == "ack":
            self.pull[self.sda] = True
        elif what == "release_sda":
            self.pull[self.sda] = False
        elif what == "release_scl":
            self.pull[self.scl] = False
        elif what == "send_bit":
            if self._state == "tx" and self._send is not None and self._bits < 8:
                bit = (self._send >> (7 - self._bits)) & 1
                self.pull[self.sda] = bit == 0
                self._bits += 1


# ---------------------------------------------------------------------------
# checkers over the resolved bus (Bench traces)
# ---------------------------------------------------------------------------


def chip_pulls_scl_while_high(bench, scl: int) -> list[int]:
    """Cycles in which the chip starts pulling SCL while SCL was high."""
    bad = []
    lv = bench.line(scl)
    for i in range(1, len(lv)):
        c = bench.c0 + i
        if bench.chip_pulls(c, scl) and not bench.chip_pulls(c - 1, scl) and lv[i - 1] == 1:
            bad.append(c)
    return bad


def chip_sda_changes(bench, sda: int) -> list[int]:
    """Cycles in which the chip starts or stops pulling SDA."""
    return [bench.c0 + i for i in range(1, len(bench.level))
            if bench.chip_pulls(bench.c0 + i, sda) != bench.chip_pulls(bench.c0 + i - 1, sda)]


def chip_sda_changes_while_scl_high(bench, sda: int, scl: int) -> list[int]:
    lv = bench.line(scl)
    return [c for c in chip_sda_changes(bench, sda)
            if lv[c - bench.c0] == 1 and lv[c - bench.c0 - 1] == 1]


@dataclass
class BusEvent:
    kind: str  # start | stop | byte
    cycle: int
    data: int = 0
    ack: bool = False


def decode(bench, sda: int, scl: int) -> list[BusEvent]:
    """Independent bus monitor: START, STOP, and each byte with its ACK bit."""
    s, k = bench.line(sda), bench.line(scl)
    ev: list[BusEvent] = []
    bits: list[int] = []
    for i in range(1, len(s)):
        c = bench.c0 + i
        if k[i] == 1 and k[i - 1] == 1 and s[i - 1] != s[i]:
            ev.append(BusEvent("start" if s[i] == 0 else "stop", c))
            bits = []
        elif k[i - 1] == 0 and k[i] == 1:
            bits.append(s[i])
            if len(bits) == 9:
                ev.append(BusEvent("byte", c, sum(b << (7 - j) for j, b in enumerate(bits[:8])),
                                   bits[8] == 0))
                bits = []
    return ev


class I2cRival:
    """A second controller that starts its transfer on the same START and shares
    the clock (wired-AND SCL, UM10204 §3.1.8): it puts the bits of each byte in
    ``data`` on SDA, each ``t_hd`` cycles after SCL falls, and releases SDA for
    each ACK clock. It does not generate SCL for its bytes (gate-0 limit: no
    clock synchronisation between two clock generators is modelled).

    With ``stop=True`` it ends its transfer itself once SCL has stayed high for
    ``idle`` cycles after its last ACK clock: it pulls SCL low, pulls SDA low,
    releases SCL and then SDA (a STOP, with ``timing``)."""

    def __init__(self, sda: int, scl: int, data, t_hd: int = 2, stop: bool = False,
                 idle: int = 200, timing: Timing = FAST):
        self.sda, self.scl, self.t_hd = sda, scl, t_hd
        self.data = [data] if isinstance(data, int) else list(data)
        self.byte = self.data[0]
        self.stop, self.idle, self.t = stop, idle, timing
        self._prev = [1] * 8
        self._k = 0  # index into data
        self._bit = -1  # -1 idle; 0..7 next data bit; 8 ACK clock pending; 9 in ACK clock
        self._pull = False
        self._scl_pull = False
        self._at: Optional[tuple[int, bool]] = None
        self._stop_gen: Optional[Iterator[int]] = None
        self._stop_wait = 0
        self._high = 0
        self.done = False
        self.stopped = False

    def drive(self, c: int) -> dict[int, int]:
        if self._at is not None and c >= self._at[0]:
            self._pull = self._at[1]
            self._at = None
        out = {self.sda: 0} if self._pull else {}
        if self._scl_pull:
            out[self.scl] = 0
        return out

    def _stop_seq(self) -> Iterator[int]:
        self._scl_pull = True
        yield self.t.low // 2
        self._pull = True
        yield self.t.low // 2
        self._scl_pull = False
        while self._prev[self.scl] != 1:
            yield 1
        yield self.t.su_sto
        self._pull = False
        yield self.t.buf
        self.stopped = True

    def observe(self, c, level, out, oe) -> None:
        sda, scl = level[self.sda], level[self.scl]
        psda, pscl = self._prev[self.sda], self._prev[self.scl]
        self._prev = list(level)
        if self._stop_gen is not None:
            self._stop_wait -= 1
            if self._stop_wait <= 0:
                try:
                    self._stop_wait = next(self._stop_gen)
                except StopIteration:
                    self._stop_gen = None
            return
        if self.done:
            if self.stop and not self.stopped:
                self._high = self._high + 1 if scl == 1 else 0
                if self._high >= self.idle:
                    self._stop_gen = self._stop_seq()
                    self._stop_wait = next(self._stop_gen)
            return
        if self._bit < 0 and scl == 1 and pscl == 1 and psda == 1 and sda == 0:
            self._bit = 0  # START seen: the first bit goes out after SCL falls
            self._pull = True  # a START is SDA low: hold it like the other controller
        elif self._bit >= 0 and pscl == 1 and scl == 0:
            if self._bit == 9:  # end of the ACK clock: next byte, or done
                self._k += 1
                if self._k >= len(self.data):
                    self.done = True
                    return
                self._bit = 0
            if self._bit < 8:
                b = self.data[self._k]
                self._at = (c + self.t_hd, ((b >> (7 - self._bit)) & 1) == 0)
                self._bit += 1
            else:
                self._at = (c + self.t_hd, False)  # release for the ACK clock
                self._bit = 9
                if self._k == len(self.data) - 1:
                    self.done = True  # the chip may stop clocking after this ACK
