"""Full-chip lockstep bench (gate 3, VER-04/05): `tk2_chip` driven through its
SPI pins, against the ISS.

Each cycle the bench
  1. applies the pins (an SPI host model drives ui[2:0]),
  2. reads the host operations the RTL command layer decoded in that cycle and
     issues the same ISS host operations (Chip.host_*),
  3. compares everything gate 3 compares (shadow3: cluster, configuration,
     FIFOs, status) plus the STATUS byte snapshot on CS_n fall and the uo pins,
  4. clocks both.
So the ISS executes the transactions the RTL decoded. Whether the RTL decoded
the right ones, and returned the right bytes, is checked one level up: the
SPI host methods (cfg_write, imem_read, pull, ...) compare what the host sent
and received with the operations and ISS read results of the transaction.

Starts from the reset state of CFG-04 with IMEM and DMEM zero in both (IMEM-05
and DMEM-05 leave them undefined; the RTL arrays are set through the backdoor
once, before cycle 0).
"""

from __future__ import annotations

import ctypes
import random
from dataclasses import dataclass, field
from typing import Optional

from tick import iss2
from tick.assembler import Image
from tick.cfg2 import CFG_BYTES, OFF_PER_L, THREAD0_BASE, THREAD1_BASE

from . import layout_chip as LC
from .build import build
from .shadow import Mismatch
from .shadow3 import RtlSoc, Shadow3, _snapshot

PER_L_RESET = 0x80   # CFG-04


def reset_cfg_bytes() -> bytearray:
    raw = bytearray(CFG_BYTES)
    for base in (THREAD0_BASE, THREAD1_BASE):
        raw[base + OFF_PER_L] = PER_L_RESET
    return raw


class _LibChip:
    _lib = None

    @classmethod
    def get(cls):
        if cls._lib is None:
            lib = ctypes.CDLL(str(build(level="chip")))
            lib.tk2_new.restype = ctypes.c_void_p
            for fn in ("tk2_free", "tk2_clock", "tk2_fifo_clear_all"):
                getattr(lib, fn).argtypes = [ctypes.c_void_p]
            lib.tk2_set.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.tk2_get.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.tk2_imem_write.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
            lib.tk2_dmem_write.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
            lib.tk2_dmem_read_all.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.tk2_cfg_poke.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
            lib.tk2_fifo_load.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                          ctypes.POINTER(ctypes.c_uint16)]
            assert lib.tk2_in_bits() == LC.IN_W and lib.tk2_out_bits() == LC.OUT_W
            cls._lib = lib
        return cls._lib


class RtlChip(RtlSoc):
    def __init__(self) -> None:  # noqa: D401 - same interface as RtlSoc
        self.lib = _LibChip.get()
        self.h = self.lib.tk2_new()
        self._in_n = (LC.IN_W + 7) // 8
        self._out = ctypes.create_string_buffer((LC.OUT_W + 7) // 8)
        self._dm = ctypes.create_string_buffer(64)

    def set_inputs(self, values: dict[str, int]) -> None:
        self.lib.tk2_set(self.h, LC.pack(LC.IN_FLAT, values).to_bytes(self._in_n, "little"))

    def outputs(self) -> dict[str, int]:
        self.lib.tk2_get(self.h, self._out)
        return LC.unpack(LC.OUT_FLAT, int.from_bytes(self._out.raw, "little"))


class ChipMismatch(AssertionError):
    pass


@dataclass
class Txn:
    """Host operations the RTL decoded during one SPI transaction, with the
    ISS's answer to each read."""
    status_iss: Optional[int] = None
    ops: list = field(default_factory=list)


class ChipBench:
    """`tk2_chip` + ISS in lockstep, with an SPI host model."""

    def __init__(self, image: Optional[Image] = None, sclk_div: int = 8, seed: int = 1,
                 jitter: int = 0) -> None:
        img = image or Image(words=[0] * iss2.IMEM_WORDS, symbols={})
        self.chip = iss2.Chip(Image(words=[0] * iss2.IMEM_WORDS, symbols={}), reset_cfg_bytes())
        self.sh = Shadow3(rtl=RtlChip())
        self.sh._sync(self.chip)          # RTL := ISS reset state (cfg, IMEM, DMEM)
        self.sh.post = _snapshot(self.chip)
        self.rtl = self.sh.rtl
        self.ui = 0b100                    # CS_n high, SCLK low
        self.pads = 0xFF                   # uio_in
        self.sclk_div = sclk_div
        self.jitter = jitter
        self.rng = random.Random(seed)
        self.cycles = 0
        self.txn = Txn()
        self.image = img

    # -- one clock -------------------------------------------------------------
    def cycle(self) -> dict[str, int]:
        chip, rtl = self.chip, self.rtl
        rtl.set_inputs({"ui_in": self.ui, "uio_in": self.pads})
        o = rtl.outputs()
        ins: dict[str, int] = {}
        reads: dict = {}
        log = self.txn.ops
        for t in range(2):
            ins[f"hop_push_t{t}"] = (o["hop_push"] >> t) & 1
            ins[f"hop_pull_t{t}"] = (o["hop_pull"] >> t) & 1
            if ins[f"hop_push_t{t}"]:
                chip.host_push(t, o["hop_push_byte"], bool(o["hop_push_last"]), bool(o["hop_push_cmd"]))
                log.append(("push", t, o["hop_push_byte"], o["hop_push_last"], o["hop_push_cmd"]))
            if ins[f"hop_pull_t{t}"]:
                log.append(("pull", t, chip.host_pull(t)))
        if o["hop_cfg_we"]:
            chip.host_cfg_write(o["hop_cfg_addr"], o["hop_cfg_wdata"])
            log.append(("cfg_w", o["hop_cfg_addr"], o["hop_cfg_wdata"]))
        if o["hop_cfg_re"]:
            log.append(("cfg_r", o["hop_cfg_raddr"], chip.host_cfg_read(o["hop_cfg_raddr"])))
        if o["hop_imem_we"]:
            chip.host_imem_write(o["hop_imem_addr"], o["hop_imem_wdata"])
            log.append(("imem_w", o["hop_imem_addr"], o["hop_imem_wdata"]))
        if o["hop_imem_re"]:
            reads["imem"] = o["hop_imem_addr"]
            log.append(("imem_r", o["hop_imem_addr"], chip.host_imem_read(o["hop_imem_addr"])))
        if o["hop_dmem_we"]:
            chip.host_dmem_write(o["hop_dmem_addr"], o["hop_dmem_wdata"])
            log.append(("dmem_w", o["hop_dmem_addr"], o["hop_dmem_wdata"]))
        if o["hop_dmem_re"]:
            reads["dmem"] = o["hop_dmem_addr"]
            log.append(("dmem_r", o["hop_dmem_addr"], chip.host_dmem_read(o["hop_dmem_addr"])))
        if o["hop_linkerr_set"]:
            chip.host_link_error(o["hop_linkerr_set"])
            log.append(("link_err", o["hop_linkerr_set"]))
        ins["hop_cfg_raddr"] = o["hop_cfg_raddr"]

        diffs = self.sh._compare(chip, ins, reads)
        if o["hl_cs_fall"]:
            self.txn.status_iss = chip.status_byte()
            if o["hl_status"] != self.txn.status_iss:
                diffs.append(("status_byte", self.txn.status_iss, o["hl_status"]))
        st = chip.uo_status()
        uo_want = ((st["tick1"] << 7) | (st["miss1"] << 6) | (st["tick0"] << 5) | (st["miss0"] << 4)
                   | (st["err"] << 3) | (st["run"] << 2) | (st["irq"] << 1))
        if (o["uo_out"] & 0xFE) != uo_want:
            diffs.append(("uo_out[7:1]", uo_want, o["uo_out"] & 0xFE))
        if diffs:
            raise ChipMismatch(str(Mismatch(chip.cycle, diffs, ins)))
        chip.step([(self.pads >> i) & 1 for i in range(8)])
        rtl.clock()
        self.cycles += 1
        return o

    def idle(self, n: int) -> None:
        for _ in range(n):
            self.cycle()

    # -- SPI host model (mode 0) -------------------------------------------------
    def _set(self, sclk: Optional[int] = None, mosi: Optional[int] = None,
             cs_n: Optional[int] = None) -> None:
        if sclk is not None:
            self.ui = (self.ui & ~1) | sclk
        if mosi is not None:
            self.ui = (self.ui & ~2) | (mosi << 1)
        if cs_n is not None:
            self.ui = (self.ui & ~4) | (cs_n << 2)

    def _half(self) -> int:
        return self.sclk_div // 2 + (self.rng.randint(0, self.jitter) if self.jitter else 0)

    def xfer(self, tx: list[int], bits: Optional[int] = None) -> list[int]:
        """One transaction: CS_n low, `tx` bytes (or only the first `bits`
        bits: an abort), CS_n high. Returns the bytes on MISO (a partial last
        byte is left-aligned)."""
        self.txn = Txn()
        nbits = len(tx) * 8 if bits is None else bits
        self._set(sclk=0, mosi=(tx[0] >> 7) & 1 if tx else 0, cs_n=0)
        self.idle(4)
        rx = [0] * len(tx)
        for k in range(nbits):
            byte, bit = divmod(k, 8)
            self._set(mosi=(tx[byte] >> (7 - bit)) & 1)
            self.idle(self._half())
            # rising edge: the host samples MISO as the chip drives it now
            miso = self.rtl.outputs()["uo_out"] & 1
            rx[byte] |= miso << (7 - bit)
            self._set(sclk=1)
            self.idle(self._half())
            self._set(sclk=0)
        self.idle(4)
        self._set(cs_n=1)
        self.idle(5)
        return rx

    # -- transactions with SPI-level checks ----------------------------------------
    def _ops(self, kind: str) -> list:
        return [op for op in self.txn.ops if op[0] == kind]

    def _expect(self, cond: bool, msg: str) -> None:
        if not cond:
            raise ChipMismatch(f"{msg}\n  ops: {self.txn.ops}")

    def nop(self) -> int:
        rx = self.xfer([0x00])
        self._expect(rx[0] == self.txn.status_iss, f"STATUS {rx[0]:#x} != ISS {self.txn.status_iss:#x}")
        self._expect(not self.txn.ops, "NOP decoded operations")
        return rx[0]

    def cfg_write(self, addr: int, data: list[int]) -> None:
        rx = self.xfer([0x01, addr] + list(data))
        self._expect(rx[0] == self.txn.status_iss, "STATUS")
        want = [(a & 0xFF, d) for a, d in zip(range(addr, addr + len(data)), data)]
        got = [(op[1], op[2]) for op in self._ops("cfg_w")]
        # CTRL (0x01) is written at CS_n rise, after the other bytes
        if any(a == 1 for a, _ in want):
            ctrl = [w for w in want if w[0] == 1][-1]
            want = [w for w in want if w[0] != 1] + [ctrl]
        self._expect(got == want, f"CFG_WRITE ops {got} != {want}")

    def cfg_read(self, addr: int, n: int) -> list[int]:
        rx = self.xfer([0x02, addr, 0x00] + [0x00] * n)
        self._expect(rx[0] == self.txn.status_iss, "STATUS")
        ops = self._ops("cfg_r")
        self._expect([op[1] for op in ops[:n]] == [(addr + i) & 0xFF for i in range(n)],
                     "CFG_READ addresses")
        self._expect(rx[3:] == [op[2] for op in ops[:n]], f"CFG_READ data {rx[3:]} vs ISS {ops}")
        return rx[3:]

    def imem_write(self, waddr: int, words: list[int]) -> None:
        tx = [0x03, waddr]
        for w in words:
            tx += [(w >> 8) & 0xFF, w & 0xFF]
        rx = self.xfer(tx)
        self._expect(rx[0] == self.txn.status_iss, "STATUS")
        got = [(op[1], op[2]) for op in self._ops("imem_w")]
        want = [((waddr + i) & 0x7F, w) for i, w in enumerate(words)]
        self._expect(got == want, f"IMEM_WRITE ops {got} != {want}")

    def imem_read(self, waddr: int, n: int) -> list[Optional[int]]:
        rx = self.xfer([0x04, waddr, 0x00] + [0x00] * (2 * n))
        self._expect(rx[0] == self.txn.status_iss, "STATUS")
        ops = self._ops("imem_r")
        self._expect([op[1] for op in ops[:n]] == [(waddr + i) & 0x7F for i in range(n)],
                     "IMEM_READ addresses")
        words = [(rx[3 + 2 * i] << 8) | rx[4 + 2 * i] for i in range(n)]
        self._expect(words == [op[2] or 0 for op in ops[:n]], f"IMEM_READ data {words} vs ISS {ops}")
        return [op[2] for op in ops[:n]]

    def dmem_write(self, addr: int, data: list[int]) -> None:
        rx = self.xfer([0x05, addr] + list(data))
        self._expect(rx[0] == self.txn.status_iss, "STATUS")
        got = [(op[1], op[2]) for op in self._ops("dmem_w")]
        want = [((addr + i) % 64, d) for i, d in enumerate(data)]
        self._expect(got == want, f"DMEM_WRITE ops {got} != {want}")

    def dmem_read(self, addr: int, n: int) -> list[Optional[int]]:
        rx = self.xfer([0x06, addr, 0x00] + [0x00] * n)
        self._expect(rx[0] == self.txn.status_iss, "STATUS")
        ops = self._ops("dmem_r")
        self._expect([op[1] for op in ops[:n]] == [(addr + i) % 64 for i in range(n)],
                     "DMEM_READ addresses")
        self._expect(rx[3:] == [op[2] or 0 for op in ops[:n]], f"DMEM_READ data {rx[3:]} vs ISS {ops}")
        return [op[2] for op in ops[:n]]

    def push(self, t: int, data: list[int], cmd: bool = False, last: bool = False) -> None:
        rx = self.xfer([0x10 | (t << 2) | (int(cmd) << 1) | int(last)] + list(data))
        self._expect(rx[0] == self.txn.status_iss, "STATUS")
        got = [op[1:] for op in self._ops("push")]
        want = [(t, d, int(last and i == len(data) - 1), int(cmd)) for i, d in enumerate(data)]
        self._expect(got == want, f"PUSH ops {got} != {want}")

    def pull(self, t: int, n: int) -> list[Optional[tuple[int, int]]]:
        """n TAGBYTE/DATA pairs; None for an empty slot (VALID=0)."""
        rx = self.xfer([0x20 | t, 0x00] + [0x00] * (2 * n))
        self._expect(rx[0] == self.txn.status_iss, "STATUS")
        pulls = self._ops("pull")
        out: list[Optional[tuple[int, int]]] = []
        k = 0
        for i in range(n):
            tag, data = rx[2 + 2 * i], rx[3 + 2 * i]
            if tag & 0x80:
                self._expect(tag & 0x7C == 0, f"TAGBYTE {tag:#x}")
                self._expect(k < len(pulls) and pulls[k][2] == (tag & 3, data),
                             f"PULL pair {i}: ({tag & 3}, {data}) vs ISS {pulls[k:k + 1]}")
                out.append((tag & 3, data))
                k += 1
            else:
                self._expect(tag == 0 and data == 0, f"empty PULL pair {tag:#x} {data:#x}")
                out.append(None)
        self._expect(k == len(pulls), "PULL consumed entries not sent")
        return out

    # -- convenience -----------------------------------------------------------------
    def load_image(self, img: Image) -> None:
        words = list(img.words)
        for a in range(0, len(words), 32):
            self.imem_write(a, words[a:a + 32])
