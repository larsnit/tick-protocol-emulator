"""Single source of truth for Tick ISA encodings (docs/isa.md § Encoding)."""

from __future__ import annotations

from enum import IntEnum


class Op(IntEnum):
    SET = 0b0000
    IN = 0b0001
    WAIT = 0b0010
    JMP = 0b0011
    LDI = 0b0100
    ALU = 0b0101
    XFER = 0b0110
    PULL = 0b0111
    PUSH = 0b1000
    MFS = 0b1001
    MTS = 0b1010
    LDM = 0b1011  # LDM/STM; store bit distinguishes
    ALUI = 0b1100
    # 0b1101..0b1111 reserved (CORE-13: NOP + ERR.ILL)


class AluFn(IntEnum):
    MOV = 0
    ADD = 1
    SUB = 2
    AND = 3
    OR = 4
    XOR = 5
    CMP = 6
    SHR = 7


class AluiFn(IntEnum):
    ADD = 0
    AND = 1
    XOR = 2
    CMP = 3


class JmpCond(IntEnum):
    AL = 0
    Z = 1
    NZ = 2
    C = 3
    NC = 4
    R1DEC = 5  # r1--; jump if was non-zero
    E0 = 6
    E1 = 7
    E2 = 8
    E3 = 9
    TK = 10
    LAST = 11
    CMD = 12
    HE = 13
    ERR = 14
    ARB = 15


class WaitTc(IntEnum):
    NONE = 0b00
    REARM = 0b01
    STOP = 0b10
    IDLE = 0b11


class XferMode(IntEnum):
    OUT = 0
    IN = 1
    BOTH = 2


class PushTag(IntEnum):
    DATA = 0
    EOF = 1
    ERR = 2
    EVT = 3


class Spr(IntEnum):
    RX = 0
    RXH = 1
    TIME_L = 2
    TIME_H = 3
    EVF = 4
    ERR = 5
    PER_L = 6
    PER_M = 7
    PER_H = 8
    PHASE_L = 9
    PHASE_H = 10
    ECFG = 11
    PC = 12
    ID = 13
    EVCLR = 14
    SIG = 15


class ErrBit(IntEnum):
    MISS = 0
    UNDER = 1
    OVERRUN = 2
    ARB = 3
    MAP = 4
    CFG = 5
    ILL = 6


class EventKind(IntEnum):
    LEVEL_LOW = 0
    LEVEL_HIGH = 1
    EDGE_RISE = 2
    EDGE_FALL = 3
    QUAL_FALL_WHILE_HIGH = 4
    QUAL_RISE_WHILE_HIGH = 5
    HOST_DATA = 6
    HOST_SPACE = 7
    SIG = 8


class MissPolicy(IntEnum):
    FLAG = 0
    TRAP = 1
    SEND_DEFAULT = 2
    STRETCH = 3


class PinMode(IntEnum):
    INPUT = 0
    PUSHPULL = 1
    OPENDRAIN = 2


class TickSource(IntEnum):
    TIMER = 0
    PIN_EDGE = 1


# Machine constants (requirements §2 / §4a)
IMEM_WORDS = 128
N_THREADS = 2
N_CONTEXTS = N_THREADS  # alias for v0.2 call sites inside sw/
DMEM_BYTES = 64
N_LOGICAL_PINS = 4
N_EVENTS = 4
L_OUT = 1
L_IN = 2
L_IN_FILTERED = 3
L_OWN = L_OUT + L_IN
READBACK_LATENCY = L_OWN  # own-drive → IN; equals L_IN_FILTERED numerically
HOST_FIFO_DEPTH = 8
ID_VALUE = 0x24  # v1: version nibble | imem size code | context count
ID_V2 = 0x39  # CFG-08: rev 3 | IMEM code 2 (=128) | threads−1
DEFAULT_BYTE = 0xFF

ALU_NAMES = {fn.name.lower(): fn for fn in AluFn}
ALUI_NAMES = {
    "addi": AluiFn.ADD,
    "andi": AluiFn.AND,
    "xori": AluiFn.XOR,
    "cmpi": AluiFn.CMP,
}
JMP_NAMES = {
    "al": JmpCond.AL,
    "z": JmpCond.Z,
    "nz": JmpCond.NZ,
    "c": JmpCond.C,
    "nc": JmpCond.NC,
    "r1--": JmpCond.R1DEC,
    "e0": JmpCond.E0,
    "e1": JmpCond.E1,
    "e2": JmpCond.E2,
    "e3": JmpCond.E3,
    "tk": JmpCond.TK,
    "last": JmpCond.LAST,
    "cmd": JmpCond.CMD,
    "he": JmpCond.HE,
    "err": JmpCond.ERR,
    "arb": JmpCond.ARB,
}
SPR_NAMES = {spr.name.lower(): spr for spr in Spr}
TC_NAMES = {
    None: WaitTc.NONE,
    "rearm": WaitTc.REARM,
    "stop": WaitTc.STOP,
    "idle": WaitTc.IDLE,
}
XFER_MODE_NAMES = {"out": XferMode.OUT, "in": XferMode.IN, "both": XferMode.BOTH}
PUSH_TAG_NAMES = {
    "data": PushTag.DATA,
    "eof": PushTag.EOF,
    "err": PushTag.ERR,
    "evt": PushTag.EVT,
}


def encode_set(timed: bool, oe: bool, mask: int, val: int) -> int:
    return (
        (Op.SET << 12)
        | ((1 if timed else 0) << 11)
        | ((1 if oe else 0) << 10)
        | ((mask & 0xF) << 6)
        | ((val & 0xF) << 2)
    )


def decode_set(word: int) -> dict:
    return {
        "timed": bool(word & (1 << 11)),
        "oe": bool(word & (1 << 10)),
        "mask": (word >> 6) & 0xF,
        "val": (word >> 2) & 0xF,
    }


def encode_in(timed: bool, lp: int) -> int:
    return (Op.IN << 12) | ((1 if timed else 0) << 11) | ((lp & 0x3) << 9)


def decode_in(word: int) -> dict:
    return {"timed": bool(word & (1 << 11)), "lp": (word >> 9) & 0x3}


def encode_wait(tc: int, evmask: int, q: bool = False) -> int:
    return (
        (Op.WAIT << 12)
        | ((tc & 0x3) << 10)
        | ((evmask & 0x1F) << 5)
        | ((1 if q else 0) << 4)
    )


def decode_wait(word: int) -> dict:
    return {
        "tc": (word >> 10) & 0x3,
        "evmask": (word >> 5) & 0x1F,
        "q": bool(word & (1 << 4)),
    }


def encode_jmp(cond: int, addr: int) -> int:
    return (Op.JMP << 12) | ((cond & 0xF) << 8) | ((addr & 0x7F) << 1)


def decode_jmp(word: int) -> dict:
    return {"cond": (word >> 8) & 0xF, "addr": (word >> 1) & 0x7F}


def encode_ldi(rd: int, imm: int) -> int:
    return (Op.LDI << 12) | ((rd & 0x3) << 10) | (imm & 0xFF)


def decode_ldi(word: int) -> dict:
    return {"rd": (word >> 10) & 0x3, "imm": word & 0xFF}


def encode_alu(fn: int, rd: int, rs: int) -> int:
    return (Op.ALU << 12) | ((fn & 0x7) << 9) | ((rd & 0x3) << 7) | ((rs & 0x3) << 5)


def decode_alu(word: int) -> dict:
    return {
        "fn": (word >> 9) & 0x7,
        "rd": (word >> 7) & 0x3,
        "rs": (word >> 5) & 0x3,
    }


def encode_xfer(rs: int, n: int, mode: int) -> int:
    # n is 1..16 encoded as 0..15. XFER width: out/both ≤8; in may be ≤16.
    if mode in (XferMode.OUT, XferMode.BOTH) and n > 8:
        raise ValueError("XFER out/both width must be 1..8")
    if mode == XferMode.IN and not (1 <= n <= 16):
        raise ValueError("XFER in width must be 1..16")
    if not 1 <= n <= 16:
        raise ValueError("XFER n must be 1..16")
    return (Op.XFER << 12) | ((rs & 0x3) << 10) | (((n - 1) & 0xF) << 6) | ((mode & 0x3) << 4)


def decode_xfer(word: int) -> dict:
    return {
        "rs": (word >> 10) & 0x3,
        "n": ((word >> 6) & 0xF) + 1,
        "mode": (word >> 4) & 0x3,
    }


def encode_pull(rd: int, nb: bool) -> int:
    return (Op.PULL << 12) | ((rd & 0x3) << 10) | ((1 if nb else 0) << 9)


def decode_pull(word: int) -> dict:
    return {"rd": (word >> 10) & 0x3, "nb": bool(word & (1 << 9))}


def encode_push(rs: int, tag: int) -> int:
    return (Op.PUSH << 12) | ((rs & 0x3) << 10) | ((tag & 0x3) << 8)


def decode_push(word: int) -> dict:
    return {"rs": (word >> 10) & 0x3, "tag": (word >> 8) & 0x3}


def encode_mfs(rd: int, spr: int) -> int:
    return (Op.MFS << 12) | ((rd & 0x3) << 10) | ((spr & 0xF) << 6)


def decode_mfs(word: int) -> dict:
    return {"rd": (word >> 10) & 0x3, "spr": (word >> 6) & 0xF}


def encode_mts(rs: int, spr: int) -> int:
    return (Op.MTS << 12) | ((rs & 0x3) << 10) | ((spr & 0xF) << 6)


def decode_mts(word: int) -> dict:
    return {"rs": (word >> 10) & 0x3, "spr": (word >> 6) & 0xF}


def encode_ldm(rd: int, rb: int, off: int) -> int:
    return (
        (Op.LDM << 12)
        | (0 << 11)
        | ((rd & 0x3) << 9)
        | ((rb & 0x3) << 7)
        | ((off & 0x3F) << 1)
    )


def encode_stm(rs: int, rb: int, off: int) -> int:
    return (
        (Op.LDM << 12)
        | (1 << 11)
        | ((rs & 0x3) << 9)
        | ((rb & 0x3) << 7)
        | ((off & 0x3F) << 1)
    )


def decode_ldm_stm(word: int) -> dict:
    return {
        "store": bool(word & (1 << 11)),
        "reg": (word >> 9) & 0x3,
        "rb": (word >> 7) & 0x3,
        "off": (word >> 1) & 0x3F,
    }


def encode_alui(fn: int, rd: int, imm: int) -> int:
    return (Op.ALUI << 12) | ((fn & 0x3) << 10) | ((rd & 0x3) << 8) | (imm & 0xFF)


def decode_alui(word: int) -> dict:
    return {
        "fn": (word >> 10) & 0x3,
        "rd": (word >> 8) & 0x3,
        "imm": word & 0xFF,
    }


def decode(word: int) -> dict:
    op_n = (word >> 12) & 0xF
    try:
        op = Op(op_n)
    except ValueError:
        return {"op": op_n, "raw": word, "reserved": True}
    d: dict = {"op": op, "raw": word}
    if op == Op.SET:
        d.update(decode_set(word))
    elif op == Op.IN:
        d.update(decode_in(word))
    elif op == Op.WAIT:
        d.update(decode_wait(word))
    elif op == Op.JMP:
        d.update(decode_jmp(word))
    elif op == Op.LDI:
        d.update(decode_ldi(word))
    elif op == Op.ALU:
        d.update(decode_alu(word))
    elif op == Op.XFER:
        d.update(decode_xfer(word))
    elif op == Op.PULL:
        d.update(decode_pull(word))
    elif op == Op.PUSH:
        d.update(decode_push(word))
    elif op == Op.MFS:
        d.update(decode_mfs(word))
    elif op == Op.MTS:
        d.update(decode_mts(word))
    elif op == Op.LDM:
        d.update(decode_ldm_stm(word))
    elif op == Op.ALUI:
        d.update(decode_alui(word))
    return d
