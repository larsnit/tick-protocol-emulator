"""ALU, XFER, SPR path, queue ordering, and same-cycle JMP flags."""

from __future__ import annotations

from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, FallingEdge, Timer

ROOT = Path(__file__).resolve().parents[2]

from tick import EventKind, Machine, MissPolicy, PinMode, TickSource, assemble
from tick.cfg import dict_to_bytes
from tick.host_link import HostLink
from tick.isa import *
from lib.lockstep_harness import start_run, rtl_pads, UO_RUN_LEAD_CYCLES, lockstep_pins, rtl_run_pad_trace
from lib.rtl_only import RTL_ONLY
from lib.lockstep import lockstep_ext
from lib.pads import pin_pair, pin0_trace, iss_pad_trace
from lib.host_fifo import pop_host_word, pop_host_data


async def _start(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    host = HostLink(dut)
    await host.reset()
    return host


async def _run_until_pin(dut, pin: int, val: int, cycles: int = 80) -> bool:
    for _ in range(cycles):
        await RisingEdge(dut.clk)
        oe = int(dut.uio_oe.value)
        out = int(dut.uio_out.value)
        if (oe >> pin) & 1 and ((out >> pin) & 1) == val:
            return True
    return False


def _pp_cfg(per: float = 4.0, **extra):
    cfg = {
        "per": per,
        "msb_first": False,
        "dout_lp": 0,
        "din_lp": 1,
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
            {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 0},
        ],
    }
    cfg.update(extra)
    return cfg


@cocotb.test()
async def alu_sub_borrow_equality(dut):
    """Check: alu sub borrow equality."""
    host = await _start(dut)
    await host.load_default_cfg( _pp_cfg())
    src = """
    LDI r0, 1
    LDI r1, 2
    ALU SUB r0, r1
    JMP C, borrow
    bad0: JMP AL, bad0
    borrow:
    LDI r0, 5
    LDI r1, 5
    ALU SUB r0, r1
    JMP Z, eq
    bad1: JMP AL, bad1
    eq: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.run()
    assert await _run_until_pin(dut, 2, 1)


@cocotb.test()
async def alu_cmp_same_as_sub_flags(dut):
    """Check: alu cmp same as sub flags."""
    host = await _start(dut)
    await host.load_default_cfg( _pp_cfg())
    src = """
    LDI r0, 1
    LDI r1, 2
    ALU CMP r0, r1
    JMP C, ok
    bad: JMP AL, bad
    ok: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.run()
    assert await _run_until_pin(dut, 2, 1)


@cocotb.test()
async def alu_shr_carry(dut):
    """Check: alu shr carry."""
    host = await _start(dut)
    await host.load_default_cfg( _pp_cfg())
    src = """
    LDI r0, 5
    ALU SHR r0, r0
    JMP C, ok
    bad: JMP AL, bad
    ok: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.run()
    assert await _run_until_pin(dut, 2, 1)


@cocotb.test()
async def alu_logic_and_mov_clear_c(dut):
    """Check: alu logic and mov clear c."""
    host = await _start(dut)
    await host.load_default_cfg( _pp_cfg())
    src = """
    LDI r0, 0x80
    LDI r1, 0x80
    ALU ADD r0, r1
    JMP C, had_c
    bad0: JMP AL, bad0
    had_c:
    LDI r0, 0xF0
    LDI r1, 0x0F
    ALU AND r0, r1
    JMP NC, and_ok
    bad1: JMP AL, bad1
    and_ok:
    LDI r0, 0xFF
    LDI r1, 0x01
    ALU ADD r0, r1
    JMP C, had_c2
    bad2: JMP AL, bad2
    had_c2:
    ALU MOV r0, r1
    JMP NC, mov_ok
    bad3: JMP AL, bad3
    mov_ok: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.run()
    assert await _run_until_pin(dut, 2, 1, cycles=40)


@cocotb.test()
async def jmp_r1dec_zero_and_one(dut):
    """Check: jmp r1dec zero and one."""
    host = await _start(dut)
    await host.load_default_cfg( _pp_cfg())
    src = """
    LDI r1, 0
    JMP r1--, skip0
    SET lp2=1
    JMP AL, after0
    skip0: SET lp2=0
    after0:
    LDI r1, 1
    JMP r1--, took
    bad: JMP AL, bad
    took: SET lp3=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.run()
    saw2 = saw3 = False
    for _ in range(40):
        await RisingEdge(dut.clk)
        oe = int(dut.uio_oe.value)
        out = int(dut.uio_out.value)
        if (oe >> 2) & 1 and (out >> 2) & 1:
            saw2 = True
        if (oe >> 3) & 1 and (out >> 3) & 1:
            saw3 = True
    assert saw2 and saw3, (saw2, saw3)


@cocotb.test()
async def time_lh_latch_across_carry(dut):
    """MFS TIME_L latches high; TIME_H returns latch after counter wraps past 255."""
    host = await _start(dut)
    await host.load_default_cfg( _pp_cfg(per=2.0))
    # Start timer, burn ~300 cycles via r1-- loop, then read TIME_L/H and show on pins.
    src = """
    SET.T lp0=1
    LDI r1, 255
    burn: JMP r1--, burn
    MFS r0, TIME_L
    MFS r1, TIME_H
    ALU OR r0, r1
    JMP NZ, ok
    bad: JMP AL, bad
    ok: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.run()
    assert await _run_until_pin(dut, 2, 1, cycles=400)


@cocotb.test()
async def err_w1c_only_written_bits(dut):
    """Check: err w1c only written bits."""
    host = await _start(dut)
    cfg = _pp_cfg()
    cfg["pins"] = [
        {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1},
        {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 0},
        {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
        {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 0},
    ]
    await host.load_default_cfg( cfg)
    src = """
    LDI r0, 0
    LDI r0, 0
    PULL.NB r0
    LDI r1, 0x02
    MTS ERR, r1
    MFS r0, ERR
    LDI r1, 0x10
    ALU AND r0, r1
    JMP NZ, map_remains
    bad: JMP AL, bad
    map_remains: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.run()
    assert await _run_until_pin(dut, 2, 1, cycles=40)


@cocotb.test()
async def overrun_two_xfer_jmp_err(dut):
    """Check: overrun two xfer jmp err."""
    host = await _start(dut)
    await host.load_default_cfg( _pp_cfg(per=2.0))
    src = """
    LDI r0, 0x55
    XFER r0, 2, out
    XFER r0, 2, out
    LDI r1, 40
    wait: JMP r1--, wait
    MFS r0, ERR
    LDI r1, 0x04
    ALU AND r0, r1
    JMP NZ, got
    bad: JMP AL, bad
    got: JMP ERR, ok
    bad2: JMP AL, bad2
    ok: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.run()
    assert await _run_until_pin(dut, 2, 1, cycles=120)


@cocotb.test()
async def xfer_in_16bit_rx_rxh(dut):
    """16-bit XFER in with pin held high → RX=0xFF, RXH=0xFF (MSB or LSB)."""
    host = await _start(dut)
    cfg = _pp_cfg(per=2.0, msb_first=False, dout_lp=0, din_lp=1)
    cfg["pins"] = [
        {"physical": 0, "mode": PinMode.INPUT, "idle": 1},
        {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
        {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
        {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 0},
    ]
    await host.load_default_cfg( cfg)
    src = """
    XFER 16, in
    LDI r1, 60
    wait: JMP r1--, wait
    MFS r0, RX
    LDI r1, 0xFF
    ALU CMP r0, r1
    JMP NZ, bad
    MFS r0, RXH
    LDI r1, 0xFF
    ALU CMP r0, r1
    JMP Z, ok
    bad: JMP AL, bad
    ok: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    dut.uio_in.value = 0x01  # pin0 high for IN sample on dout_lp
    await host.run()
    assert await _run_until_pin(dut, 2, 1, cycles=200)


@cocotb.test()
async def mts_pc_jump_table(dut):
    """Check: mts pc jump table."""
    host = await _start(dut)
    await host.load_default_cfg( _pp_cfg())
    src = """
    PULL r0
    MTS PC, r0
    hang: JMP AL, hang
    h0: SET lp2=1
    loop0: JMP AL, loop0
    h1: SET lp3=1
    loop1: JMP AL, loop1
    """
    words = assemble(src)
    # Find handler addresses from assembled labels via disassembly of known layout:
    # 0 PULL, 1 MTS, 2 hang, 3 h0, 4 loop0, 5 h1, 6 loop1
    await host.load_program(words)
    await host.push(5)  # jump to h1
    await host.run()
    assert await _run_until_pin(dut, 3, 1, cycles=40)


@cocotb.test()
async def pull_nb_default_under(dut):
    """Check: pull nb default under."""
    host = await _start(dut)
    cfg = _pp_cfg()
    cfg["default_byte"] = 0xA5
    await host.load_default_cfg( cfg)
    src = """
    PULL.NB r0
    LDI r1, 0xA5
    ALU CMP r0, r1
    JMP NZ, bad
    MFS r0, ERR
    LDI r1, 0x02
    ALU AND r0, r1
    JMP NZ, ok
    bad: JMP AL, bad
    ok: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.run()
    assert await _run_until_pin(dut, 2, 1)


@cocotb.test()
async def jmp_sees_same_cycle_wait_flags(dut):
    """WAIT tick → JMP TK and IN.T → JMP C see same-cycle flag updates (isa.md §3.1)."""
    host = await _start(dut)
    cfg = _pp_cfg(per=4.0)
    cfg["pins"] = [
        {"physical": 0, "mode": PinMode.INPUT, "idle": 1},
        {"physical": 1, "mode": PinMode.INPUT, "idle": 1},
        {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 0},
        {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 0},
    ]
    await host.load_default_cfg( cfg)
    src = """
    WAIT tick
    JMP TK, got_tk
    bad_tk: JMP AL, bad_tk
    got_tk:
    IN.T lp0
    JMP C, got_c
    bad_c: JMP AL, bad_c
    got_c: SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    dut.uio_in.value = 0x01  # phys0 high for IN.T → C=1
    await host.run()
    assert await _run_until_pin(dut, 2, 1, cycles=120)


@cocotb.test()
async def mfs_time_l_matches_iss_post_increment(dut):
    """MFS TIME_L must see the same-cycle post-increment count (ISS step order).

    SET.T starts the timer (time=0 that cycle). Three LDIs follow; MFS TIME_L
    then runs on the cycle where ISS has just incremented time to 4 (even).
    Pre-fix RTL exposed pre-increment TIME (=3, odd) and failed the JMP Z.
    """
    host = await _start(dut)
    cfg = _pp_cfg(per=4.0)
    await host.load_default_cfg( cfg)
    src = """
    SET.T lp2=0
    LDI r0, 0
    LDI r0, 1
    LDI r0, 2
    MFS r1, TIME_L
    LDI r0, 1
    ALU AND r0, r1
    JMP Z, even_ok
    bad: JMP AL, bad
    even_ok: SET lp3=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.run()
    assert await _run_until_pin(dut, 3, 1, cycles=80)


@cocotb.test()
async def push_fills_all_eight_host_fifo_slots(dut):
    """Core→host FIFO must accept HOST_FIFO_DEPTH (8) PUSHes, not DEPTH-1.

    Pre-fix RTL used pointer-full (wptr+1==rptr) and stalled on the 8th PUSH
    while ISS still accepted it — lockstep PC desync under PUSH pressure.
    """
    host = await _start(dut)
    await host.load_default_cfg( _pp_cfg())
    # Eight PUSHes then SET lp2; a 7-deep FIFO would hang forever on the 8th.
    src = """
    LDI r0, 1
    PUSH r0, data
    PUSH r0, data
    PUSH r0, data
    PUSH r0, data
    PUSH r0, data
    PUSH r0, data
    PUSH r0, data
    PUSH r0, data
    SET lp2=1
    hang: JMP AL, hang
    """
    await host.load_program(assemble(src))
    await host.run()
    assert await _run_until_pin(dut, 2, 1, cycles=40)


async def run_prog(dut, src, cycles=120):
    """Check: run prog."""
    host = HostLink(dut)
    await host.reset()
    await host.load_default_cfg()
    await host.load_program(assemble(src))
    await host.run()
    edges, prev, miss = [], None, None
    for cy in range(cycles):
        await RisingEdge(dut.clk)
        pin = int(dut.uio_out.value) & 1
        oe = int(dut.uio_oe.value) & 1
        cur = pin if oe else 1
        if prev is not None and cur != prev:
            edges.append((cy, cur))
        prev = cur
        try:
            uo = int(dut.uo_out.value)
        except ValueError:
            uo = 0
        if miss is None and ((uo >> 4) & 1):
            miss = cy
    return edges, miss


@cocotb.test()
async def queue_order_sweep(dut):
    """Queue-ordering regression: late posts must not drop edges; may MISS but not strand."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    for k in range(0, 21):
        nops = "\n".join(["ALU MOV r0, r0"] * k)
        src = f"SET.T tx=0\n{nops}\nSET.T tx=1\nSET.T tx=0\nSET.T tx=1\nhang: JMP AL, hang\n"
        edges, miss = await run_prog(dut, src)
        dut._log.info(f"k={k:2d} edges={edges} miss_at={miss}")
        assert edges != [(9, 0), (25, 1)], (k, edges)
        if k < 15:
            assert len(edges) == 4, (k, edges)
            assert [e[1] for e in edges] == [0, 1, 0, 1], (k, edges)
            assert all(b[0] - a[0] == 8 for a, b in zip(edges, edges[1:])), (k, edges)
        else:
            assert len(edges) >= 2, (k, edges)
            vals = [e[1] for e in edges]
            assert vals[0] == 0
            for a, b in zip(vals, vals[1:]):
                assert a != b


MISS_VEC__mfs_pc_on_miss_trap_matches_iss = 10


IMG__mfs_pc_on_miss_trap_matches_iss = [
    encode_set(True, False, 0x1, 0x1),
    encode_jmp(JmpCond.AL, 1),
    *[encode_jmp(JmpCond.AL, 2) for _ in range(8)],
    encode_mfs(1, Spr.PC),
    encode_jmp(JmpCond.AL, 11),
]


CFG__mfs_pc_on_miss_trap_matches_iss = {
    "per": 4.0,
    "phase": 0,
    "tick_source": TickSource.TIMER,
    "miss_policy": MissPolicy.TRAP,
    "miss_vector": MISS_VEC__mfs_pc_on_miss_trap_matches_iss,
    "pins": [{"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1}],
    "events": [],
}


@cocotb.test(skip=RTL_ONLY)
async def mfs_pc_on_miss_trap_matches_iss(dut):
    """Check: mfs pc on miss trap matches iss."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    m = Machine()
    m.load(IMG__mfs_pc_on_miss_trap_matches_iss, [CFG__mfs_pc_on_miss_trap_matches_iss])
    iss = []
    for _ in range(24):
        m.step()
        iss.append((m.ctx[0].pc, m.ctx[0].regs[1]))
    assert any(pc >= MISS_VEC__mfs_pc_on_miss_trap_matches_iss and r1 == MISS_VEC__mfs_pc_on_miss_trap_matches_iss for pc, r1 in iss), iss

    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__mfs_pc_on_miss_trap_matches_iss, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__mfs_pc_on_miss_trap_matches_iss)
    # NOTE: drive uio_in before RUN for pin snap
    await start_run(host, dut)
    core = dut.user_project.core
    for cy in range(24):
        await RisingEdge(dut.clk)
        i = cy
        ipc, _ = iss[i]
        rpc = int(core.dbg_pc.value)
        assert ipc == rpc, f"pc cy={i} ISS={ipc} RTL={rpc}"


IMG__mfs_rx_does_not_soft_wake_wait = [
    encode_wait(WaitTc.NONE, 1 << 0),  # soft host WAIT → leaves wait_mask
    encode_mfs(0, Spr.RX),             # block forever (no XFER result)
    encode_set(False, False, 0x1, 0x1),  # LP0=1 — must not run while blocked
    encode_jmp(JmpCond.AL, 3),
]


CFG__mfs_rx_does_not_soft_wake_wait = {
    "per": 4.0,
    "phase": 0,
    "msb_first": False,
    "clk_en": False,
    "cpol": False,
    "cpha": False,
    "dout_lp": 0,
    "din_lp": 1,
    "tick_source": TickSource.TIMER,
    "default_byte": 0,
    "pins": [
        {"physical": 1, "mode": PinMode.PUSHPULL, "idle": 0, "glitch_filter": False},
        {"physical": 2, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
        {"physical": 3, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
        {"physical": 7, "mode": PinMode.INPUT, "idle": 0, "glitch_filter": False},
    ],
    "events": [{"kind": EventKind.HOST_DATA} for _ in range(4)],
}


HOST__mfs_rx_does_not_soft_wake_wait = [0x300 | 0x5C]


N_CYC__mfs_rx_does_not_soft_wake_wait = 32


def _iss_trace_mfs_rx_no_soft_wake():
    m = Machine()
    m.load(IMG__mfs_rx_does_not_soft_wake_wait, [CFG__mfs_rx_does_not_soft_wake_wait])
    for hw in HOST__mfs_rx_does_not_soft_wake_wait:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    tr = []
    for _ in range(N_CYC__mfs_rx_does_not_soft_wake_wait):
        m.phys_ext = [0] * 8
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        tr.append((out, oe))
    return tr


@cocotb.test()
async def mfs_rx_does_not_soft_wake_wait(dut):
    """Bug: MFS RX must not soft-wake on a stale WAIT mask; pad lockstep vs ISS."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    iss = _iss_trace_mfs_rx_no_soft_wake()
    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__mfs_rx_does_not_soft_wake_wait, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__mfs_rx_does_not_soft_wake_wait)
    for hw in HOST__mfs_rx_does_not_soft_wake_wait:
        await host.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = 0
    await start_run(host, dut)
    rtl = []
    for cy in range(N_CYC__mfs_rx_does_not_soft_wake_wait):
        dut.uio_in.value = 0
        await RisingEdge(dut.clk)
        rtl.append(rtl_pads(dut))
    for i in range(N_CYC__mfs_rx_does_not_soft_wake_wait):
        io, ie = iss[i]
        ro, re = rtl[i]
        if ie != re or (io & ie) != (ro & re):
            raise AssertionError(
                f"mismatch cy={i} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
            )
    # Phys1 must stay driven idle-0 (never SET to 1).
    for i in range(N_CYC__mfs_rx_does_not_soft_wake_wait):
        io, ie = iss[i]
        assert (ie & 0x02) != 0 and (io & 0x02) == 0, f"unexpected phys1 at cy={i}"


IMG__jmp_err_same_cycle_as_miss = [
    encode_wait(WaitTc.NONE, 1 << 4),
    encode_ldi(0, 0),
    encode_ldi(0, 1),
    encode_ldi(0, 2),
    encode_ldi(0, 3),
    encode_jmp(JmpCond.ERR, 5),  # self
    encode_set(False, False, 0x2, 0x0),
    encode_jmp(JmpCond.AL, 5),
]


CFG__jmp_err_same_cycle_as_miss = {
    "per": 4.0,
    "phase": 0,
    "msb_first": False,
    "clk_en": False,
    "cpol": False,
    "cpha": False,
    "dout_lp": 1,
    "din_lp": 0,
    "tick_source": TickSource.TIMER,
    "default_byte": 0,
    "pins": [
        {"physical": 0, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
        {"physical": 7, "mode": PinMode.OPENDRAIN, "idle": 1, "glitch_filter": False},
        {"physical": 2, "mode": PinMode.INPUT, "idle": 1, "glitch_filter": False},
        {"physical": 3, "mode": PinMode.INPUT, "idle": 0, "glitch_filter": False},
    ],
    "events": [{"kind": EventKind.HOST_DATA} for _ in range(4)],
}


N_CYC__jmp_err_same_cycle_as_miss = 40


def _iss_trace_jmp_err_same_cycle_as_miss():
    m = Machine()
    m.load(IMG__jmp_err_same_cycle_as_miss, [CFG__jmp_err_same_cycle_as_miss])
    tr = []
    for _ in range(N_CYC__jmp_err_same_cycle_as_miss):
        m.phys_ext = [0] * 8
        m.step()
        out = oe = 0
        for p in range(8):
            if m.phys_oe[p]:
                oe |= 1 << p
                out |= (m.phys_drive[p] & 1) << p
        tr.append((out, oe))
    return tr


@cocotb.test()
async def jmp_err_same_cycle_as_miss(dut):
    """Bug: JMP ERR must not take when MISS sets ERR in the same cycle incorrectly; pads match ISS."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    iss = _iss_trace_jmp_err_same_cycle_as_miss()
    host = HostLink(dut)
    await host.reset()
    await host.cfg_write_map(dict_to_bytes(0, CFG__jmp_err_same_cycle_as_miss, enable_mask=None))
    await host.cfg_write_map({0x00: 0x01})
    await host.load_program(IMG__jmp_err_same_cycle_as_miss)
    dut.uio_in.value = 0
    await start_run(host, dut)
    rtl = []
    for cy in range(N_CYC__jmp_err_same_cycle_as_miss):
        dut.uio_in.value = 0
        await RisingEdge(dut.clk)
        rtl.append(rtl_pads(dut))
    for i in range(N_CYC__jmp_err_same_cycle_as_miss):
        io, ie = iss[i]
        ro, re = rtl[i]
        if ie != re or (io & ie) != (ro & re):
            raise AssertionError(
                f"mismatch cy={i} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
            )
    for i in range(N_CYC__jmp_err_same_cycle_as_miss):
        _, ie = iss[i]
        assert (ie & 0x80) == 0, f"ISS unexpectedly drove phys7 at cy={i}"
