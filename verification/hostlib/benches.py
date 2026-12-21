"""Transports that put tick.host2 in front of a simulated chip, with bus
models on the protocol pads.

* ``RtlTransport``: the full chip (``tk2_chip`` RTL, Verilator) through its
  SPI pins, using the gate 3 bench (``rtl2.shadow.chip.ChipBench``): the SPI
  host model drives ui[2:0] and samples uo[0]; the ISS runs in lockstep and
  every cycle is compared (cluster, configuration, FIFOs, status, pads).
* ``ModelTransport`` (sw/tick/host2_model.py): the ISS alone.

Both drive the same bus models (verification/bus) through
``verification.bus.harness.Bench``. A device added after the program load is
shifted in time (``Late``), so its schedule starts when it is attached.
"""

from __future__ import annotations

from tick.assembler import Image
from tick import iss2
from tick.host2_model import ModelTransport

from rtl2.shadow.chip import ChipBench, ChipMismatch, reset_cfg_bytes
from bus.harness import Bench

N_PINS = 8


class Late:
    """A bus device whose time starts at cycle ``offset``."""

    def __init__(self, dev, offset: int) -> None:
        self.dev, self.offset = dev, offset

    def drive(self, c):
        return self.dev.drive(c - self.offset) if c >= self.offset else {}

    def observe(self, c, level, out, oe):
        if c >= self.offset:
            self.dev.observe(c - self.offset, level, out, oe)

    def __getattr__(self, name):
        return getattr(self.dev, name)


class _RtlPads:
    """The chip as verification.bus.harness.Bench sees it: the RTL pads."""

    def __init__(self, b: "BusChipBench") -> None:
        self.b = b

    @property
    def cycle(self) -> int:
        return self.b.chip.cycle

    def _pads(self):
        o = self.b.rtl.outputs()
        out = [(o["uio_out"] >> i) & 1 for i in range(N_PINS)]
        oe = [(o["uio_oe"] >> i) & 1 for i in range(N_PINS)]
        iss_out, iss_oe = self.b.chip.pad_out, self.b.chip.pad_oe
        if oe != list(iss_oe) or [o_ & e for o_, e in zip(out, oe)] != \
                [o_ & e for o_, e in zip(iss_out, iss_oe)]:
            raise ChipMismatch(f"cycle {self.cycle}: pads RTL out {out} oe {oe} "
                               f"vs ISS out {iss_out} oe {iss_oe}")
        return out, oe

    @property
    def pad_out(self):
        return self._pads()[0]

    @property
    def pad_oe(self):
        return self._pads()[1]

    def step(self, lvl) -> None:
        self.b._chip_cycle(lvl)


class BusChipBench(ChipBench):
    """ChipBench whose uio pads are resolved every cycle against bus models."""

    def __init__(self, rise=None, **kw) -> None:
        super().__init__(**kw)
        self.bus = Bench(_RtlPads(self), [], [], rise=dict(rise or {}))
        self._o = None

    def cycle(self):
        self.bus._step()
        return self._o

    def _chip_cycle(self, lvl) -> None:
        self.pads = sum((v & 1) << i for i, v in enumerate(lvl))
        self._o = ChipBench.cycle(self)

    def attach(self, dev):
        d = Late(dev, self.chip.cycle)
        self.bus.devices.append(d)
        return dev


class RtlTransport:
    def __init__(self, bench: BusChipBench, gap: int = 0) -> None:
        self.bench = bench
        self.gap = gap
        self.log: list[bytes] = []

    def xfer(self, tx: bytes) -> bytes:
        self.log.append(bytes(tx))
        rx = bytes(self.bench.xfer(list(tx)))
        if self.gap:
            self.bench.idle(self.gap)
        return rx

    # common interface with ModelBench
    def idle(self, n: int) -> None:
        self.bench.idle(n)

    @property
    def bus(self):
        return self.bench.bus

    @property
    def chip(self):
        return self.bench.chip

    def attach(self, dev):
        return self.bench.attach(dev)


def rtl_target(sclk_div: int = 8, rise=None, seed: int = 1, jitter: int = 0) -> RtlTransport:
    return RtlTransport(BusChipBench(rise=rise, sclk_div=sclk_div, seed=seed, jitter=jitter))


class ModelBench:
    """The ISS behind ModelTransport, with the same bus resolution."""

    def __init__(self, rise=None, cycles_per_byte: int = 64) -> None:
        self.chip = iss2.Chip(Image(words=[0] * iss2.IMEM_WORDS, symbols={}), reset_cfg_bytes())
        self.bus = Bench(self.chip, [], [], rise=dict(rise or {}))
        self.mt = ModelTransport(self.chip, cycles_per_byte=cycles_per_byte)
        self.mt.step = self._step_n

    def _step_n(self, n: int = 1) -> None:
        self.bus.step(n)

    def xfer(self, tx: bytes) -> bytes:
        return self.mt.xfer(tx)

    def idle(self, n: int) -> None:
        self.bus.step(n)

    def attach(self, dev):
        self.bus.devices.append(Late(dev, self.chip.cycle))
        return dev


def model_target(rise=None, cycles_per_byte: int = 64) -> ModelBench:
    return ModelBench(rise=rise, cycles_per_byte=cycles_per_byte)
