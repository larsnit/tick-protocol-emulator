"""Host-link transport onto the ISS (no hardware, no RTL simulator).

``ModelTransport(chip).xfer(tx)`` turns the bytes of one SPI transaction into
the ISS host operations the chip's command layer performs (``Chip.host_*``),
one byte at a time, and steps the ISS ``cycles_per_byte`` cycles per byte so
running programs advance while the host talks to them. It returns the bytes
the chip would put on MISO.

It is a functional model of the command layer for whole-byte transactions
(what ``tick.host2`` sends), not a cycle model of the SPI pins: transactions
with a partial unit (an odd IMEM byte count) are refused instead of guessed.
``verification/hostlib/test_host2_chip.py`` checks it against the full-chip RTL
byte for byte.

Pads: ``pads`` (8 levels) is applied on every step; ``on_step(chip)`` may
return the levels instead (a bus model).
"""

from __future__ import annotations

from typing import Callable, Optional

from . import host2 as H
from .iss2 import Chip

N_PINS = 8


class ModelTransport:
    def __init__(self, chip: Chip, cycles_per_byte: int = 64,
                 on_step: Optional[Callable[[Chip], list]] = None) -> None:
        self.chip = chip
        self.cycles_per_byte = cycles_per_byte
        self.on_step = on_step
        self.pads = [1] * N_PINS
        self.log: list[bytes] = []

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            lv = self.on_step(self.chip) if self.on_step else self.pads
            self.chip.step(list(lv))

    def _byte_time(self) -> None:
        self.step(max(1, self.cycles_per_byte))

    def xfer(self, tx: bytes) -> bytes:
        tx = bytes(tx)
        self.log.append(tx)
        chip = self.chip
        rx = bytearray(len(tx))
        if not tx:
            return bytes(rx)
        rx[0] = chip.status_byte()
        cmd = tx[0]
        self._byte_time()
        if cmd == H.CMD_NOP:
            for _ in tx[1:]:
                self._byte_time()
        elif cmd == H.CMD_CFG_WRITE:
            self._cfg_write(tx)
        elif cmd in (H.CMD_CFG_READ, H.CMD_DMEM_READ):
            self._read(tx, rx, chip.host_cfg_read if cmd == H.CMD_CFG_READ else chip.host_dmem_read,
                       0xFF if cmd == H.CMD_CFG_READ else H.DMEM_BYTES - 1)
        elif cmd == H.CMD_IMEM_WRITE:
            self._imem_write(tx)
        elif cmd == H.CMD_IMEM_READ:
            self._imem_read(tx, rx)
        elif cmd == H.CMD_DMEM_WRITE:
            if len(tx) > 1:
                addr = tx[1]
                self._byte_time()
                for d in tx[2:]:
                    chip.host_dmem_write(addr % H.DMEM_BYTES, d)
                    addr += 1
                    self._byte_time()
        elif cmd & 0xF0 == H.CMD_PUSH:
            self._push(tx, cmd)
        elif cmd in (H.CMD_PULL, H.CMD_PULL | 1):
            self._pull(tx, rx, cmd & 1)
        else:
            chip.host_link_error(H.LINKERR_BADCMD)
            for _ in tx[1:]:
                self._byte_time()
        self.step(4)          # CS_n high
        return bytes(rx)

    # -- commands -------------------------------------------------------------
    def _cfg_write(self, tx: bytes) -> None:
        chip = self.chip
        if len(tx) < 2:
            return
        addr = tx[1]
        self._byte_time()
        ctrl = None
        for d in tx[2:]:
            if addr == H.REG_CTRL:
                ctrl = d                      # CTRL acts at CS_n rise
            else:
                chip.host_cfg_write(addr, d)
            addr = (addr + 1) & 0xFF
            self._byte_time()
        if ctrl is not None:
            chip.host_cfg_write(H.REG_CTRL, ctrl)

    def _read(self, tx: bytes, rx: bytearray, fn, mask: int) -> None:
        if len(tx) < 2:
            return
        addr = tx[1]
        self._byte_time()
        if len(tx) > 2:
            self._byte_time()                 # dummy
        for i in range(3, len(tx)):
            v = fn(addr & mask)
            rx[i] = v if v is not None else 0
            addr += 1
            self._byte_time()

    def _imem_write(self, tx: bytes) -> None:
        if len(tx) < 2:
            return
        if (len(tx) - 2) % 2:
            raise ValueError("IMEM_WRITE with a partial word: not modelled")
        waddr = tx[1]
        self._byte_time()
        for i in range(2, len(tx), 2):
            self._byte_time()
            self.chip.host_imem_write(waddr & (H.IMEM_WORDS - 1), (tx[i] << 8) | tx[i + 1])
            waddr += 1
            self._byte_time()

    def _imem_read(self, tx: bytes, rx: bytearray) -> None:
        if len(tx) < 2:
            return
        if len(tx) > 3 and (len(tx) - 3) % 2:
            raise ValueError("IMEM_READ ending inside a word: not modelled")
        waddr = tx[1]
        self._byte_time()
        if len(tx) > 2:
            self._byte_time()
        for i in range(3, len(tx), 2):
            w = self.chip.host_imem_read(waddr & (H.IMEM_WORDS - 1))
            w = w if w is not None else 0
            rx[i], rx[i + 1] = w >> 8, w & 0xFF
            waddr += 1
            self._byte_time()
            self._byte_time()

    def _push(self, tx: bytes, cmd: int) -> None:
        t, is_cmd, last = (cmd >> 2) & 1, bool(cmd & 2), bool(cmd & 1)
        if cmd & 0x08:
            self.chip.host_link_error(H.LINKERR_BADCMD)
            return
        held = None
        for d in tx[1:]:
            if held is not None:
                self.chip.host_push(t, held, last=False, cmd=is_cmd)
            held = d
            self._byte_time()
        if held is not None:
            self.chip.host_push(t, held, last=last, cmd=is_cmd)

    def _pull(self, tx: bytes, rx: bytearray, t: int) -> None:
        if len(tx) < 2:
            return
        if (len(tx) - 2) % 2:
            raise ValueError("PULL ending inside a pair: not modelled")
        self._byte_time()                      # dummy
        for i in range(2, len(tx), 2):
            fifo = self.chip.fifos.t2h[t].entries
            if fifo:
                tag, data = fifo[0]
                rx[i], rx[i + 1] = 0x80 | (tag & 3), data
                self._byte_time()
                self.chip.host_pull(t)         # consumed after the DATA byte
                self._byte_time()
            else:
                self._byte_time()
                self._byte_time()
