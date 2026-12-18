"""Gate 3: the full chip (tk2_chip) through its SPI pins, in lockstep with the
ISS every cycle (rtl2/shadow/chip.py). Host-link commands of HL-01/02, the
access rules of IMEM-02..04, D3 and CFG-02, CS_n aborts, FIFO overflow, soft
reset (FIFO-04), STATUS and IRQ (HL-03, HL-06), a program loaded and run over
SPI, and a random transaction mix (VER-05, protocol stimulus).
"""

from __future__ import annotations

import random

import pytest

from tick.assembler import link_threads
from tick.cfg2 import THREAD0_BASE, THREAD1_BASE, Cfg2
from tick.isa import PinMode

from rtl2.shadow.chip import ChipBench

ID_V2 = 0x39
ECHO = """
start: PULL r0
       PUSH r0, DATA
       JMP AL, start
"""
ECHO_EVT = ECHO.replace("DATA", "EVT")     # T1 echoes with tag EVT (3)


def thread_cfg(start0: int, start1: int) -> Cfg2:
    cfg = Cfg2()
    base = {"pins": [{"physical": i, "mode": PinMode.INPUT, "idle": 1} for i in range(4)]}
    from tick.cfg2 import dict_to_thread_cfg
    cfg.threads[0] = dict_to_thread_cfg({**base, "start_pc": start0})
    cfg.threads[1] = dict_to_thread_cfg({**base, "start_pc": start1})
    return cfg


def configure(b: ChipBench, cfg: Cfg2) -> None:
    raw = cfg.to_bytes()
    b.cfg_write(THREAD0_BASE, list(raw[THREAD0_BASE:THREAD0_BASE + 0x1E]))
    b.cfg_write(THREAD1_BASE, list(raw[THREAD1_BASE:THREAD1_BASE + 0x1E]))


def echo_chip(sclk_div: int = 8, jitter: int = 0, seed: int = 1) -> ChipBench:
    img = link_threads([ECHO, ECHO_EVT])
    b = ChipBench(sclk_div=sclk_div, jitter=jitter, seed=seed)
    b.load_image(img)
    configure(b, thread_cfg(0, img.symbols["t1_start"]))
    b.cfg_write(0x00, [0x03])          # ENABLE both
    b.cfg_write(0x01, [0x01])          # CTRL.RUN (acts at CS_n rise)
    return b


def test_HL01_status_and_id():
    b = ChipBench()
    st = b.nop()
    assert st & 0x03 == 0x01                       # live-chip marker
    assert b.cfg_read(0x05, 1) == [ID_V2]          # CFG-08
    regs = b.cfg_read(0x00, 8)
    assert regs[2] == 8 and regs[6] == 8           # TX_FREE0/1 (HL-03)
    assert regs[3] == 0 and regs[7] == 0           # RX_COUNT0/1


@pytest.mark.parametrize("div", [8, 10])
def test_HL01_cfg_imem_dmem_roundtrip(div):
    rng = random.Random(div)
    b = ChipBench(sclk_div=div)
    blk = [rng.randrange(256) for _ in range(0x1E)]
    b.cfg_write(THREAD1_BASE, blk)
    back = b.cfg_read(THREAD1_BASE, 0x20)
    assert back[0x1E:] == [0, 0]                   # reserved (CFG-07)
    words = [rng.randrange(1 << 16) for _ in range(128)]
    for a in range(0, 128, 32):
        b.imem_write(a, words[a:a + 32])
    assert b.imem_read(0, 128) == words            # IMEM-01, auto-increment
    data = [rng.randrange(256) for _ in range(64)]
    b.dmem_write(0, data)                          # HL-02
    assert b.dmem_read(0, 64) == data
    assert b.dmem_read(62, 4) == data[62:] + data[:2]   # DMEM-01 wrap


def test_HL02_echo_program_both_threads():
    b = echo_chip()
    assert b.nop() & 0x80                          # RUN
    b.push(0, [0x11, 0x22, 0x33], last=True)
    b.push(1, [0xA1, 0xA2], cmd=True)
    b.idle(20)
    assert b.cfg_read(0x03, 1) == [3] and b.cfg_read(0x07, 1) == [2]
    assert b.pull(0, 4) == [(0, 0x11), (0, 0x22), (0, 0x33), None]
    assert b.pull(1, 2) == [(3, 0xA1), (3, 0xA2)]


def test_IMEM02_03_D3_rejected_while_enabled():
    """IMEM-02, IMEM-03, DMEM-03 (D3): host IMEM/DMEM access while a thread is
    enabled is rejected with LINKERR.IMEM_REJECTED; W1C clears it."""
    b = echo_chip()
    b.imem_write(5, [0xFFFF])
    assert b.chip.linkerr & 0x4                    # IMEM_REJECTED
    assert b.imem_read(0, 1) == [None]
    b.dmem_write(3, [7])
    assert b.dmem_read(3, 1) == [None]
    b.cfg_write(0x04, [0x0F])                      # W1C
    assert b.chip.linkerr == 0


def test_CFG02_write_to_enabled_thread_sets_err():
    b = echo_chip()
    before = b.cfg_read(THREAD0_BASE + 0x08, 1)
    b.cfg_write(THREAD0_BASE + 0x08, [before[0] ^ 0x55])
    b.idle(4)
    st = b.nop()
    assert st & 0x08                               # ERR
    assert b.cfg_read(THREAD0_BASE + 0x08, 1) == before


def test_HL_badcmd_and_aborts():
    b = ChipBench()
    b.xfer([0x7E, 0x12, 0x34])
    assert b.chip.linkerr & 0x1                    # BADCMD
    b.cfg_write(0x04, [0x0F])
    # IMEM_WRITE aborted after HI: no write, ABORTED (IMEM-04)
    b.xfer([0x03, 0x10, 0xAB, 0xCD, 0xEF])
    assert b.chip.linkerr & 0x8
    assert b.imem_read(0x10, 2) == [0xABCD, 0]
    b.cfg_write(0x04, [0x0F])
    # partial byte: discarded, no error
    b.xfer([0x05, 0x01, 0x99], bits=20)
    assert b.chip.linkerr == 0 and b.dmem_read(1, 1) == [0]


def test_HL_pull_abort_mid_pair_keeps_entry():
    b = echo_chip()
    b.push(0, [0x5A])
    b.idle(20)
    b.xfer([0x20, 0x00, 0x00], bits=24)            # TAGBYTE sent, DATA not
    assert b.chip.linkerr & 0x8
    assert b.pull(0, 1) == [(0, 0x5A)]


def test_HL05_overflow_and_push_last():
    img = link_threads(["hang: JMP AL, hang\n", "hang: JMP AL, hang\n"])
    b = ChipBench()
    b.load_image(img)
    b.push(1, list(range(10)), last=True)
    assert b.chip.linkerr & 0x2                    # OVERFLOW
    assert b.cfg_read(0x06, 1) == [0]              # TX_FREE1
    assert b.cfg_read(0x02, 1) == [8]              # T0 untouched
    st = b.nop()
    assert st & 0x10                               # TX_FULL


def test_FIFO04_soft_reset_over_spi():
    b = ChipBench()
    b.push(0, [1, 2, 3])
    b.push(1, [4])
    b.cfg_write(0x01, [0x02])                      # SOFT_RESET
    assert b.cfg_read(0x02, 1) == [8] and b.cfg_read(0x06, 1) == [8]


def test_HL06_irq_per_thread():
    b = echo_chip()
    b.cfg_write(0x01, [0x21])                      # RUN + IRQ_EN_RX for T1 only
    b.push(0, [9])
    b.idle(20)
    assert not (b.nop() & 0x40)
    b.push(1, [8])
    b.idle(20)
    assert b.nop() & 0x40 and b.rtl.outputs()["uo_out"] & 0x02
    b.pull(1, 1)
    assert not (b.nop() & 0x40)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_VER05_random_transactions(seed):
    """Random command mix with random SCLK jitter and aborts; every cycle in
    lockstep, every transaction checked at the SPI level."""
    rng = random.Random(seed)
    b = echo_chip(jitter=3, seed=seed)
    for _ in range(60):
        k = rng.randrange(12)
        t = rng.randrange(2)
        if k == 0:
            b.push(t, [rng.randrange(256) for _ in range(rng.randint(1, 9))],
                   cmd=rng.random() < 0.3, last=rng.random() < 0.5)
        elif k == 1:
            b.pull(t, rng.randint(1, 6))
        elif k == 2:
            b.cfg_read(rng.randrange(0x50), rng.randint(1, 6))
        elif k == 3:
            b.cfg_write(rng.choice([0x04, 0x08, THREAD0_BASE + rng.randrange(0x20)]),
                        [rng.randrange(256)])
        elif k == 4:
            b.cfg_write(0x01, [rng.choice([0x01, 0x05, 0x0D, 0x31, 0x03])])
        elif k == 5:
            b.cfg_write(0x00, [rng.randrange(4)])
        elif k == 6:
            b.imem_read(rng.randrange(128), rng.randint(1, 3))
        elif k == 7:
            b.dmem_read(rng.randrange(64), rng.randint(1, 3))
        elif k == 8:
            b.dmem_write(rng.randrange(64), [rng.randrange(256)])
        elif k == 9:
            n = rng.randint(1, 4)
            b.xfer([rng.randrange(256) for _ in range(n)], bits=rng.randint(1, 8 * n))
        elif k == 10:
            b.nop()
        else:
            b.idle(rng.randint(1, 30))
    assert b.cycles > 5000


def test_CFG04_reset_state():
    """The RTL configuration right after rst_n, before any backdoor or host
    write: every byte 0 except PER_L = 0x80; ENABLE, CTRL, LINKERR 0."""
    from rtl2.shadow.chip import RtlChip, reset_cfg_bytes
    rtl = RtlChip()
    rtl.set_inputs({"ui_in": 0b100, "uio_in": 0xFF})
    o = rtl.outputs()
    want = reset_cfg_bytes()
    assert o["cfg_t0"].to_bytes(32, "little") == bytes(want[THREAD0_BASE:THREAD0_BASE + 32])
    assert o["cfg_t1"].to_bytes(32, "little") == bytes(want[THREAD1_BASE:THREAD1_BASE + 32])
    assert o["enable_w_t0"] == o["enable_w_t1"] == 0
    assert o["ctrl"] == 0 and o["linkerr"] == 0 and o["uo_out"] == 0


def test_CFG07_storage_masks_match_cfg2():
    """CFG-01, CFG-03, CFG-07: the flat map over SPI. 0xFF written to every thread byte reads back as the cfg2 field masks
    (the lockstep compares all configuration bytes with the ISS every cycle)."""
    b = ChipBench()
    for base in (THREAD0_BASE, THREAD1_BASE):
        b.cfg_write(base, [0xFF] * 0x20)
        got = b.cfg_read(base, 0x20)
        raw = Cfg2.from_bytes(bytes([0] * base) + bytes([0xFF] * 0x20)
                              + bytes(0x50 - base - 0x20)).to_bytes()
        assert got == list(raw[base:base + 0x20])
        b.cfg_write(base, [0x00] * 0x20)
        assert b.cfg_read(base, 0x20) == [0] * 0x20


def test_CFG05_mts_per_is_config_storage():
    """CFG-05: MTS PER_L/PHASE_L from the thread writes the same bytes the host
    reads at PER_L / PHASE_L of that thread's block."""
    src = """
    start: LDI r1, 0x5A
           MTS per_l, r1
           LDI r1, 0x33
           MTS phase_l, r1
    hang:  JMP AL, hang
    """
    img = link_threads([src, "hang: JMP AL, hang\n"])
    b = ChipBench()
    b.load_image(img)
    configure(b, thread_cfg(0, img.symbols["t1_start"]))
    b.cfg_write(0x00, [0x01])
    b.cfg_write(0x01, [0x01])
    b.idle(30)
    assert b.cfg_read(THREAD0_BASE + 0x09, 1) == [0x5A]
    assert b.cfg_read(THREAD0_BASE + 0x0C, 1) == [0x33]


def test_CFG06_level_trap_rejected_at_enable():
    """CFG-06 / EV-06: a trap on a level event kind is a configuration error
    found at enable: ERR.CFG is set and the thread does not run."""
    img = link_threads(["hang: JMP AL, hang\n", "hang: JMP AL, hang\n"])
    b = ChipBench()
    b.load_image(img)
    configure(b, thread_cfg(0, img.symbols["t1_start"]))
    b.cfg_write(THREAD0_BASE + 0x10, [0x00, 0x03])     # EV0: kind 0 (level), trap on
    b.cfg_write(0x00, [0x01])
    b.cfg_write(0x01, [0x01])
    b.idle(10)
    assert b.nop() & 0x08                             # ERR
    assert not b.chip.core.enable_r[0]
