"""Gate 5 pad-level bench: the full `tk2_chip` RTL seen only at its pins.

`PadChip` looks like `tick.iss2.Chip` to `verification.bus.harness.Bench`
(``cycle``, ``pad_out``, ``pad_oe``, ``step(pad_in)``, ``host_push``,
``host_pull``), but:

* the pads are the RTL's ``uio_out`` / ``uio_oe`` and the bus models drive the
  RTL's ``uio_in``;
* everything the host does goes over the SPI host link (``ui[2:0]``, MISO on
  ``uo[0]``) at SCLK = f_clk / ``sclk_div`` (HL-01: at most f_clk/8): loading
  IMEM and configuration, ENABLE and RUN, and every FIFO byte. FIFO traffic is
  run by a non-blocking SPI host engine, one clock per ``step``, so the bus
  models keep running while a transaction is on the wire;
* underneath, `rtl2.shadow.chip.ChipBench` keeps the ISS in lockstep and
  compares the whole chip state, the pins and the STATUS byte every cycle, and
  every transaction is checked at SPI level against the operations the RTL
  decoded.

Reading ISS state (``trace``, ``lanes``, ``core``) is therefore reading the
RTL's state. Cycle numbers count from the end of the RUN write (``epoch``), so
device models written for the ISS benches (which start at cycle 0 with RUN
already on) work unchanged.

The host engine knows each FIFO's fill level when it decides (as if it had read
TX_FREE / RX_COUNT in the previous transaction); it never pushes more than fit.
"""

from __future__ import annotations

from collections import deque
from typing import Optional

from tick import iss2
from tick.assembler import Image
from tick.cfg2 import THREAD0_BASE, THREAD1_BASE, Cfg2

from rtl2.shadow.chip import ChipBench, ChipMismatch, Txn

STATUS_RX_AVAIL = 1 << 5
THREAD_CFG_LEN = 0x1E


class _H2tView:
    """Host -> thread FIFO as the host sees it: entries in the chip plus bytes
    queued in the host engine but not yet sent."""

    def __init__(self, pc: "PadChip", t: int) -> None:
        self._pc, self._t = pc, t

    @property
    def entries(self) -> list:
        real = self._pc.iss.fifos.h2t[self._t].entries
        return list(real) + list(self._pc._tx[self._t])

    def __getattr__(self, name):
        return getattr(self._pc.iss.fifos.h2t[self._t], name)


class _FifosView:
    def __init__(self, pc: "PadChip") -> None:
        self.h2t = [_H2tView(pc, 0), _H2tView(pc, 1)]
        self.t2h = pc.iss.fifos.t2h


class _DmemView:
    """`chip.dmem[i] = v` and `chip.dmem[a:b]` over the host link (DMEM_WRITE /
    DMEM_READ; legal only while no thread is enabled, D3)."""

    def __init__(self, pc: "PadChip") -> None:
        self._pc = pc

    def __setitem__(self, i: int, v: int) -> None:
        self._pc._blocking(lambda b: b.dmem_write(i, [v & 0xFF]))

    def __getitem__(self, k):
        if isinstance(k, slice):
            a, z, _ = k.indices(64)
            out: list = []
            self._pc._blocking(lambda b: out.extend(b.dmem_read(a, z - a)))
            return [x if x is not None else 0 for x in out]
        out1: list = []
        self._pc._blocking(lambda b: out1.extend(b.dmem_read(k, 1)))
        return out1[0] or 0


class PadChip:
    def __init__(self, image: Image, cfg: Cfg2 | bytes | bytearray, sclk_div: int = 8,
                 seed: int = 1, pull_gap: int = 8) -> None:
        assert sclk_div >= 8, "HL-01: SCLK <= f_clk/8"
        self.b = ChipBench(sclk_div=sclk_div, seed=seed)
        self.iss = self.b.chip
        self.sclk_div = sclk_div
        self.pull_gap = pull_gap
        raw = cfg.to_bytes() if isinstance(cfg, Cfg2) else bytearray(cfg)
        words = list(image.words)
        while words and words[-1] == 0:
            words.pop()
        for a in range(0, len(words), 32):
            self.b.imem_write(a, words[a:a + 32])
        for base in (THREAD0_BASE, THREAD1_BASE):
            self.b.cfg_write(base, list(raw[base:base + THREAD_CFG_LEN]))
        self.symbols = dict(image.symbols)
        self._enable = [False, False]
        self._ctrl = 0
        self.epoch: Optional[int] = None
        self._tx: list[deque] = [deque(), deque()]     # (byte, last, cmd) not yet sent
        self._rx: list[deque] = [deque(), deque()]     # (tag, data) received
        self._gen = None
        self._status = 0
        self.fifos = _FifosView(self)
        self.dmem = _DmemView(self)
        self.link_log: list[tuple] = []                # (start, end, kind, t, nbytes)

    # -- what Bench uses ---------------------------------------------------------
    @property
    def cycle(self) -> int:
        return self.iss.cycle - (self.epoch or 0)

    @property
    def pad_out(self) -> list[int]:
        v = self.b.rtl.outputs()["uio_out"]
        return [(v >> i) & 1 for i in range(8)]

    @property
    def pad_oe(self) -> list[int]:
        v = self.b.rtl.outputs()["uio_oe"]
        return [(v >> i) & 1 for i in range(8)]

    def step(self, pad_in: list[int]) -> None:
        self.b.pads = sum((int(x) & 1) << i for i, x in enumerate(pad_in))
        if self._gen is None:
            self._gen = self._engine()
        next(self._gen)              # sets ui for this cycle
        self.b.cycle()

    def host_push(self, t: int, byte: int, last: bool = False, cmd: bool = False) -> bool:
        self._tx[t].append((byte & 0xFF, bool(last), bool(cmd)))
        return True

    def host_pull(self, t: int) -> Optional[tuple[int, int]]:
        return self._rx[t].popleft() if self._rx[t] else None

    # -- ENABLE / RUN over the link ------------------------------------------------
    @property
    def enable(self) -> list[bool]:
        return list(self._enable)

    @enable.setter
    def enable(self, v: list[bool]) -> None:
        self._enable = [bool(v[0]), bool(v[1]) if len(v) > 1 else False]
        mask = int(self._enable[0]) | (int(self._enable[1]) << 1)
        self._blocking(lambda b: b.cfg_write(0x00, [mask]))

    @property
    def run(self) -> bool:
        return bool(self._ctrl & 1)

    @run.setter
    def run(self, v: bool) -> None:
        self._ctrl = (self._ctrl & ~1) | int(bool(v))
        self._blocking(lambda b: b.cfg_write(0x01, [self._ctrl]))
        if v and self.epoch is None:
            self.epoch = self.iss.cycle

    def soft_reset(self) -> None:
        self._blocking(lambda b: b.cfg_write(0x01, [self._ctrl | 2]))

    def preload(self, t: int, data: list[int], last: bool = False) -> None:
        """PUSH `data` to thread t's FIFO now, over the link (the host fills
        the FIFO before RUN, as a real host would before starting a device)."""
        assert len(data) + len(self.iss.fifos.h2t[t].entries) <= 8
        self._blocking(lambda b: b.push(t, list(data), last=last))

    # -- ISS state is the RTL's state (checked every cycle) ----------------------------
    @property
    def trace(self) -> list[dict]:
        e = self.epoch or 0
        return [dict(tr, cycle=tr["cycle"] - e) for tr in self.iss.trace]

    def __getattr__(self, name):
        if name in ("lanes", "core", "pins", "linkerr", "uo_status", "status_byte"):
            return getattr(self.iss, name)
        raise AttributeError(name)

    # -- the host engine -----------------------------------------------------------------
    def _blocking(self, fn) -> None:
        """A host transaction outside the engine (setup, ENABLE, RUN): wait for
        the engine's transaction on the wire to finish, then run `fn` on the
        blocking SPI host (pads held)."""
        while self._gen is not None and self._busy:
            self.step([(self.b.pads >> i) & 1 for i in range(8)])
        fn(self.b)

    _busy = False

    def _xfer(self, tx: list[int]):
        """ChipBench.xfer, one clock per yield. Returns MISO bytes."""
        b = self.b
        b.txn = Txn()
        b._set(sclk=0, mosi=(tx[0] >> 7) & 1, cs_n=0)
        for _ in range(4):
            yield
        rx = [0] * len(tx)
        for k in range(len(tx) * 8):
            byte, bit = divmod(k, 8)
            b._set(mosi=(tx[byte] >> (7 - bit)) & 1)
            for _ in range(b._half()):
                yield
            rx[byte] |= (b.rtl.outputs()["uo_out"] & 1) << (7 - bit)
            b._set(sclk=1)
            for _ in range(b._half()):
                yield
            b._set(sclk=0)
        for _ in range(4):
            yield
        b._set(cs_n=1)
        for _ in range(5):
            yield
        return rx

    def _check(self, cond: bool, msg: str) -> None:
        if not cond:
            raise ChipMismatch(f"{msg}\n  ops: {self.b.txn.ops}")

    def _push_txn(self, t: int):
        free = 8 - len(self.iss.fifos.h2t[t].entries)
        grp: list[tuple[int, bool, bool]] = []
        while self._tx[t] and len(grp) < free and (not grp or self._tx[t][0][2] == grp[0][2]):
            grp.append(self._tx[t].popleft())
            if grp[-1][1]:
                break
        last, cmd = grp[-1][1], grp[0][2]     # CMD applies to a whole transaction
        c0 = self.cycle
        self._busy = True
        rx = yield from self._xfer([0x10 | (t << 2) | (int(cmd) << 1) | int(last)]
                                   + [e[0] for e in grp])
        self._busy = False
        self._check(rx[0] == self.b.txn.status_iss, "STATUS")
        got = [op[1:] for op in self.b.txn.ops if op[0] == "push"]
        want = [(t, d, int(last and i == len(grp) - 1), int(cmd)) for i, (d, *_) in enumerate(grp)]
        self._check(got == want, f"PUSH ops {got} != {want}")
        self._status = rx[0]
        self.link_log.append((c0, self.cycle, "push", t, len(grp)))

    def _pull_txn(self, t: int, n: int):
        c0 = self.cycle
        self._busy = True
        rx = yield from self._xfer([0x20 | t, 0x00] + [0x00] * (2 * n))
        self._busy = False
        self._check(rx[0] == self.b.txn.status_iss, "STATUS")
        pulls = [op for op in self.b.txn.ops if op[0] == "pull"]
        k = 0
        for i in range(n):
            tag, data = rx[2 + 2 * i], rx[3 + 2 * i]
            if tag & 0x80:
                self._check(k < len(pulls) and pulls[k][2] == (tag & 3, data),
                            f"PULL pair {i}: ({tag & 3}, {data}) vs ISS {pulls[k:k + 1]}")
                self._rx[t].append((tag & 3, data))
                k += 1
            else:
                self._check(tag == 0 and data == 0, f"empty PULL pair {tag:#x} {data:#x}")
        self._check(k == len(pulls), "PULL consumed entries not sent")
        self._status = rx[0]
        self.link_log.append((c0, self.cycle, "pull", t, k))

    def _engine(self):
        """Push what is queued (up to the free FIFO space), pull what the chip
        has, otherwise leave the link idle for `pull_gap` cycles."""
        while True:
            did = False
            for t in (0, 1):
                if self._tx[t] and len(self.iss.fifos.h2t[t].entries) < 8:
                    yield from self._push_txn(t)
                    did = True
            for t in (0, 1):
                n = self.iss.fifos.t2h[t].count_r
                if n:
                    yield from self._pull_txn(t, n)
                    did = True
            if not did:
                for _ in range(self.pull_gap):
                    yield
