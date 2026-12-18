"""Gate 2 unit checks that the cluster lockstep does not reach directly.

* tb/tb_mem.sv (Verilator, --binary): IMEM-01 one synchronous read port shared
  by fetch and host read; IMEM-05 / DMEM-05 no reset of the arrays; IMEM-06 the
  latch array behaves cycle for cycle like the flip-flop array; DMEM-01 6-bit
  wrapping address; DMEM-02 one port; DMEM-04 a write is read from the next
  cycle on.
* CORE-01: the shadow compares every per-thread state field of CORE-01 in
  every cycle; a flipped bit in any of them is caught.
* ISA-02: ERR bit 6 is ILL, read back through MFS ERR in lockstep.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tick.assembler import link_threads
from tick.cfg2 import Cfg2, dict_to_thread_cfg
from tick.isa import PinMode
from tick import iss2

from rtl2.shadow import layout2
from rtl2.shadow.shadow2 import Shadow2

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not installed")
def test_IMEM01_IMEM05_IMEM06_DMEM01_DMEM02_DMEM04_DMEM05_unit_tb(tmp_path):
    src = REPO / "src" / "v2"
    cmd = ["verilator", "--binary", "--timing", "-Wno-fatal", "-Wno-lint", "-Wno-style",
           "--top-module", "tb_mem", "--Mdir", str(tmp_path / "obj"), "-o", "tbm",
           str(src / "tk2_pkg.sv"), str(src / "tk2_imem.sv"), str(src / "tk2_dmem.sv"),
           str(REPO / "verification" / "rtl2" / "tb" / "tb_mem.sv")]
    subprocess.run(cmd, check=True, capture_output=True)
    r = subprocess.run([str(tmp_path / "obj" / "tbm")], capture_output=True, text=True)
    assert r.returncode == 0 and "PASS" in r.stdout, r.stdout[-2000:]


def _cfg() -> Cfg2:
    cfg = Cfg2()
    pins = [{"physical": i, "mode": PinMode.PUSHPULL, "idle": 1} for i in range(4)]
    cfg.threads[0] = dict_to_thread_cfg({"pins": pins, "per": 4.0})
    cfg.threads[1] = dict_to_thread_cfg(
        {"pins": [{"physical": 4 + i, "mode": PinMode.INPUT, "idle": 1} for i in range(4)]})
    return cfg


PROG = """
start: LDI r0, 3
       ADDI r0, 250
       CMPI r0, 253
       STM r0, [r1+5]
       LDM r2, [r1+5]
       .word 0xD000
       MFS r3, ERR
       JMP AL, start
"""


def _run(n: int, corrupt: str | None = None):
    src = PROG.replace(".word 0xD000", "NOP")
    img = link_threads([src, "h: JMP AL, h\n"])
    nop_at = img.symbols["t0.start"] + 5
    img.words[nop_at] = 0xD000  # reserved opcode 13 (CORE-13)
    cfg = _cfg()
    cfg.threads[1].start_pc = img.symbols["t1_start"]
    chip = iss2.Chip(img, cfg)
    sh = Shadow2()
    if corrupt:
        sh.rtl.corrupt(corrupt, 12)
    chip.enable = [True, True]
    chip.run = True
    for _ in range(n):
        sh.check(chip, [1] * 8)
        if sh.mismatch:
            break
        chip.step([1] * 8)
    return chip, sh


def test_ISA02_err_bit6_is_ill():
    chip, sh = _run(40)
    assert sh.mismatch is None, sh.mismatch
    assert chip.core.threads[0].regs[3] & (1 << 6)


@pytest.mark.parametrize("fld", ["th_t0", "th_t1", "req_t0", "enable_r_t0", "parity"])
def test_CORE01_every_thread_state_field_is_compared(fld):
    """Every CORE-01 field is in the compared thread word, and a flipped bit
    in the compared outputs is reported at the cycle it appears."""
    names = {n for n, _ in layout2.THREAD_FIELDS}
    assert {"pc", "regs", "z", "c", "last", "cmd", "evf", "wreason"} <= names
    _, sh = _run(40, corrupt=fld)
    assert sh.mismatch is not None and sh.mismatch.cycle == 12
