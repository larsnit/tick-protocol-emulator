"""Tick v2 configuration byte map (requirements §9a, CFG-07)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .isa import ID_V2, MissPolicy, PinMode, TickSource

# Shared 0x00–0x0F
ADDR_ENABLE = 0x00
ADDR_CTRL = 0x01
ADDR_TX_FREE0 = 0x02
ADDR_RX_COUNT0 = 0x03
ADDR_LINKERR = 0x04
ADDR_ID = 0x05
ADDR_TX_FREE1 = 0x06
ADDR_RX_COUNT1 = 0x07

CTRL_RUN = 1 << 0
CTRL_SOFT_RESET = 1 << 1
CTRL_IRQ_EN_RX = 1 << 2
CTRL_IRQ_EN_ERR = 1 << 3

LINKERR_BADCMD = 1 << 0
LINKERR_OVERFLOW = 1 << 1
LINKERR_IMEM_REJECTED = 1 << 2
LINKERR_ABORTED = 1 << 3

THREAD0_BASE = 0x10
THREAD1_BASE = 0x30
THREAD_STRIDE = 0x20
CFG_BYTES = 0x50  # 0x00..0x4F

# Offsets within a thread block
OFF_PINMAP_LO = 0x00
OFF_PINMAP_HI = 0x01
OFF_PINMODE = 0x02
OFF_PINIDLE = 0x03
OFF_ENGINE = 0x04
OFF_CLKCFG = 0x05
OFF_TICK = 0x06
OFF_MISS = 0x07
OFF_DEFAULT = 0x08
OFF_PER_L = 0x09
OFF_PER_M = 0x0A
OFF_PER_H = 0x0B
OFF_PHASE_L = 0x0C
OFF_PHASE_H = 0x0D
OFF_START_PC = 0x0E
OFF_MISS_VEC = 0x0F
OFF_EV0_CFG = 0x10
OFF_EV0_TRAP = 0x11
OFF_GLITCH = 0x18
OFF_EV_LATCH = 0x19
OFF_SMP_DLY = 0x1A
OFF_DRV_DLY = 0x1B
OFF_OE_GATE = 0x1C
OFF_ARB_TRAP = 0x1D
# 0x1E–0x1F reserved

SHARED_REGS: list[tuple[int, str, str, str]] = [
    (0x00, "ENABLE", "R/W", "`[1:0]` thread enables"),
    (0x01, "CTRL", "R/W", "`[0]` RUN, `[1]` SOFT_RESET, `[2]` IRQ_EN_RX, `[3]` IRQ_EN_ERR; `[5:4]` IRQ_EN_RX per thread"),
    (0x02, "TX_FREE0", "R", "free entries host → T0 (0–8)"),
    (0x03, "RX_COUNT0", "R", "entries T0 → host (0–8)"),
    (0x04, "LINKERR", "R/W1C", "as v1"),
    (0x05, "ID", "R", "CFG-08 (`ID_V2`)"),
    (0x06, "TX_FREE1", "R", "free entries host → T1"),
    (0x07, "RX_COUNT1", "R", "entries T1 → host"),
]

THREAD_REGS: list[tuple[int, str, str]] = [
    (0x00, "PINMAP_LO", "`[2:0]` LP0 phys, `[6:4]` LP1 phys"),
    (0x01, "PINMAP_HI", "`[2:0]` LP2, `[6:4]` LP3"),
    (0x02, "PINMODE", "per LP `[1:0]`: 00 in, 01 push-pull, 10 open-drain"),
    (0x03, "PINIDLE", "`[3:0]`"),
    (0x04, "ENGINE", "`[1:0]` DOUT_LP, `[3:2]` DIN_LP, `[5:4]` CLK_LP, `[6]` MSB_FIRST, `[7]` CLK_EN"),
    (0x05, "CLKCFG", "`[0]` CPOL, `[1]` CPHA, `[2]` CLK_FOLLOW"),
    (0x06, "TICK", "`[0]` source, `[1]` rise, `[3:2]` tick_pin LP"),
    (0x07, "MISS", "`[1:0]` policy"),
    (0x08, "DEFAULT", "`[7:0]`"),
    (0x09, "PER_L", "20.4 fixed point"),
    (0x0A, "PER_M", "20.4 fixed point"),
    (0x0B, "PER_H", "20.4 fixed point"),
    (0x0C, "PHASE_L", ""),
    (0x0D, "PHASE_H", ""),
    (0x0E, "START_PC", "`[6:0]`"),
    (0x0F, "MISS_VEC", "`[6:0]`"),
    (0x10, "EV0_CFG", "`[3:0]` kind, `[5:4]` pin, `[7:6]` qual"),
    (0x11, "EV0_TRAP", "`[0]` trap en, `[7:1]` vector"),
    (0x12, "EV1_CFG", "same as EV0_CFG"),
    (0x13, "EV1_TRAP", "same as EV0_TRAP"),
    (0x14, "EV2_CFG", "same as EV0_CFG"),
    (0x15, "EV2_TRAP", "same as EV0_TRAP"),
    (0x16, "EV3_CFG", "same as EV0_CFG"),
    (0x17, "EV3_TRAP", "same as EV0_TRAP"),
    (0x18, "GLITCH", "`[3:0]` per-LP filter enable"),
    (0x19, "EV_LATCH", "`[3:0]` per event LATCHED"),
    (0x1A, "SMP_DLY", "`[3:0]`"),
    (0x1B, "DRV_DLY", "`[5:0]`"),
    (0x1C, "OE_GATE", "`[3:0]` LP mask, `[5:4]` event index"),
    (0x1D, "ARB_TRAP", "`[0]` trap en, `[7:1]` vector"),
]


def thread_base(t: int) -> int:
    return THREAD0_BASE if t == 0 else THREAD1_BASE


def cfg_map_markdown() -> str:
    """Markdown tables for docs/isa.md §2.1 v2 map (ISS-04 / CFG-07)."""
    lines = [
        "#### Shared (`0x00`–`0x0F`)",
        "",
        "| Addr | Name | Access | Bits |",
        "|---|---|---|---|",
    ]
    for addr, name, access, bits in SHARED_REGS:
        lines.append(f"| `0x{addr:02X}` | {name} | {access} | {bits} |")
    lines += [
        "| `0x08`–`0x0F` | — | — | reserved |",
        "",
        "#### Thread block (thread *t* at `0x10 + 0x20·t` + offset)",
        "",
        "| Off | Name | Bits |",
        "|---|---|---|",
    ]
    for off, name, bits in THREAD_REGS:
        lines.append(f"| `0x{off:02X}` | {name} | {bits} |")
    lines += [
        "| `0x1E`–`0x1F` | — | reserved |",
        "",
        f"`ID` = `0x{ID_V2:02X}` (CFG-08): `[7:4]` revision 3, `[3:2]` IMEM size code 2 (=128), `[1:0]` threads−1.",
        "",
    ]
    return "\n".join(lines)


@dataclass
class EventCfg:
    kind: int = 1
    pin: int = 0
    qual: int = 0
    trap: bool = False
    vector: int = 0
    latched: bool = False


@dataclass
class ThreadCfg:
    pinmap: list[int] = field(default_factory=lambda: [0, 1, 2, 3])
    pinmode: list[int] = field(default_factory=lambda: [int(PinMode.INPUT)] * 4)
    pinidle: list[int] = field(default_factory=lambda: [1, 1, 1, 1])
    dout_lp: int = 0
    din_lp: int = 1
    clk_lp: int = 2
    msb_first: bool = True
    clk_en: bool = False
    cpol: bool = False
    cpha: bool = False
    clk_follow: bool = False
    tick_source: int = int(TickSource.TIMER)
    tick_on_rise: bool = True
    tick_pin: int = 2
    miss_policy: int = int(MissPolicy.FLAG)
    default_byte: int = 0xFF
    per_fp: int = 8 * 16  # 20.4 fixed point
    phase: int = 0
    start_pc: int = 0
    miss_vec: int = 0
    events: list[EventCfg] = field(default_factory=lambda: [EventCfg() for _ in range(4)])
    glitch: int = 0
    ev_latch: int = 0
    smp_dly: int = 0
    drv_dly: int = 0
    oe_gate_mask: int = 0
    oe_gate_ev: int = 0
    arb_trap: bool = False
    arb_vec: int = 0


@dataclass
class Cfg2:
    """Full v2 configuration image (0x00..0x4F)."""

    enable: int = 0
    ctrl: int = 0
    linkerr: int = 0
    threads: list[ThreadCfg] = field(default_factory=lambda: [ThreadCfg(), ThreadCfg()])

    def to_bytes(self) -> bytearray:
        mem = bytearray(CFG_BYTES)
        mem[ADDR_ENABLE] = self.enable & 3
        mem[ADDR_CTRL] = self.ctrl & 0xFF
        mem[ADDR_LINKERR] = self.linkerr & 0xFF
        mem[ADDR_ID] = ID_V2
        # TX_FREE / RX_COUNT are status; pack leaves them 0
        for t in range(2):
            _pack_thread(mem, t, self.threads[t])
        return mem

    @classmethod
    def from_bytes(cls, data: bytes | bytearray) -> Cfg2:
        if len(data) < CFG_BYTES:
            data = bytearray(data) + bytearray(CFG_BYTES - len(data))
        cfg = cls(
            enable=data[ADDR_ENABLE] & 3,
            ctrl=data[ADDR_CTRL] & 0xFF,
            linkerr=data[ADDR_LINKERR] & 0xFF,
            threads=[_unpack_thread(data, 0), _unpack_thread(data, 1)],
        )
        return cfg

    def write(self, addr: int, val: int) -> None:
        """Host CFG write semantics for storage fields (status/ID ignored)."""
        addr &= 0xFF
        val &= 0xFF
        if addr == ADDR_ID or addr in (ADDR_TX_FREE0, ADDR_RX_COUNT0, ADDR_TX_FREE1, ADDR_RX_COUNT1):
            return
        if 0x08 <= addr <= 0x0F:
            return
        raw = self.to_bytes()
        if addr == ADDR_LINKERR:
            raw[addr] = raw[addr] & ~val  # W1C
        elif addr < CFG_BYTES:
            # reserved thread bytes
            off = None
            if THREAD0_BASE <= addr < THREAD0_BASE + THREAD_STRIDE:
                off = addr - THREAD0_BASE
            elif THREAD1_BASE <= addr < THREAD1_BASE + THREAD_STRIDE:
                off = addr - THREAD1_BASE
            if off is not None and off in (0x1E, 0x1F):
                return
            raw[addr] = val
        new = Cfg2.from_bytes(raw)
        self.enable, self.ctrl, self.linkerr, self.threads = (
            new.enable,
            new.ctrl,
            new.linkerr,
            new.threads,
        )


def _pack_thread(mem: bytearray, t: int, th: ThreadCfg) -> None:
    b = thread_base(t)
    pm = th.pinmap + [0, 0, 0, 0]
    mem[b + OFF_PINMAP_LO] = (pm[0] & 7) | ((pm[1] & 7) << 4)
    mem[b + OFF_PINMAP_HI] = (pm[2] & 7) | ((pm[3] & 7) << 4)
    modes = th.pinmode + [0] * 4
    mem[b + OFF_PINMODE] = (
        (modes[0] & 3)
        | ((modes[1] & 3) << 2)
        | ((modes[2] & 3) << 4)
        | ((modes[3] & 3) << 6)
    )
    idle = th.pinidle + [0] * 4
    mem[b + OFF_PINIDLE] = (
        (idle[0] & 1) | ((idle[1] & 1) << 1) | ((idle[2] & 1) << 2) | ((idle[3] & 1) << 3)
    )
    mem[b + OFF_ENGINE] = (
        (th.dout_lp & 3)
        | ((th.din_lp & 3) << 2)
        | ((th.clk_lp & 3) << 4)
        | ((1 if th.msb_first else 0) << 6)
        | ((1 if th.clk_en else 0) << 7)
    )
    mem[b + OFF_CLKCFG] = (
        (1 if th.cpol else 0)
        | ((1 if th.cpha else 0) << 1)
        | ((1 if th.clk_follow else 0) << 2)
    )
    mem[b + OFF_TICK] = (
        (th.tick_source & 1) | ((1 if th.tick_on_rise else 0) << 1) | ((th.tick_pin & 3) << 2)
    )
    mem[b + OFF_MISS] = th.miss_policy & 3
    mem[b + OFF_DEFAULT] = th.default_byte & 0xFF
    mem[b + OFF_PER_L] = th.per_fp & 0xFF
    mem[b + OFF_PER_M] = (th.per_fp >> 8) & 0xFF
    mem[b + OFF_PER_H] = (th.per_fp >> 16) & 0xF
    mem[b + OFF_PHASE_L] = th.phase & 0xFF
    mem[b + OFF_PHASE_H] = (th.phase >> 8) & 0xFF
    mem[b + OFF_START_PC] = th.start_pc & 0x7F
    mem[b + OFF_MISS_VEC] = th.miss_vec & 0x7F
    evs = list(th.events) + [EventCfg() for _ in range(4)]
    latch = th.ev_latch & 0xF
    for i in range(4):
        e = evs[i]
        mem[b + OFF_EV0_CFG + 2 * i] = (e.kind & 0xF) | ((e.pin & 3) << 4) | ((e.qual & 3) << 6)
        mem[b + OFF_EV0_TRAP + 2 * i] = (1 if e.trap else 0) | ((e.vector & 0x7F) << 1)
        if e.latched:
            latch |= 1 << i
    mem[b + OFF_GLITCH] = th.glitch & 0xF
    mem[b + OFF_EV_LATCH] = latch & 0xF
    mem[b + OFF_SMP_DLY] = th.smp_dly & 0xF
    mem[b + OFF_DRV_DLY] = th.drv_dly & 0x3F
    mem[b + OFF_OE_GATE] = (th.oe_gate_mask & 0xF) | ((th.oe_gate_ev & 3) << 4)
    mem[b + OFF_ARB_TRAP] = (1 if th.arb_trap else 0) | ((th.arb_vec & 0x7F) << 1)


def _unpack_thread(data: bytes | bytearray, t: int) -> ThreadCfg:
    b = thread_base(t)
    th = ThreadCfg()
    th.pinmap = [
        data[b + OFF_PINMAP_LO] & 7,
        (data[b + OFF_PINMAP_LO] >> 4) & 7,
        data[b + OFF_PINMAP_HI] & 7,
        (data[b + OFF_PINMAP_HI] >> 4) & 7,
    ]
    pm = data[b + OFF_PINMODE]
    th.pinmode = [pm & 3, (pm >> 2) & 3, (pm >> 4) & 3, (pm >> 6) & 3]
    pi = data[b + OFF_PINIDLE]
    th.pinidle = [pi & 1, (pi >> 1) & 1, (pi >> 2) & 1, (pi >> 3) & 1]
    eng = data[b + OFF_ENGINE]
    th.dout_lp = eng & 3
    th.din_lp = (eng >> 2) & 3
    th.clk_lp = (eng >> 4) & 3
    th.msb_first = bool(eng & (1 << 6))
    th.clk_en = bool(eng & (1 << 7))
    ck = data[b + OFF_CLKCFG]
    th.cpol = bool(ck & 1)
    th.cpha = bool(ck & 2)
    th.clk_follow = bool(ck & 4)
    tk = data[b + OFF_TICK]
    th.tick_source = tk & 1
    th.tick_on_rise = bool(tk & 2)
    th.tick_pin = (tk >> 2) & 3
    th.miss_policy = data[b + OFF_MISS] & 3
    th.default_byte = data[b + OFF_DEFAULT]
    th.per_fp = (
        data[b + OFF_PER_L]
        | (data[b + OFF_PER_M] << 8)
        | ((data[b + OFF_PER_H] & 0xF) << 16)
    )
    th.phase = data[b + OFF_PHASE_L] | (data[b + OFF_PHASE_H] << 8)
    th.start_pc = data[b + OFF_START_PC] & 0x7F
    th.miss_vec = data[b + OFF_MISS_VEC] & 0x7F
    th.glitch = data[b + OFF_GLITCH] & 0xF
    th.ev_latch = data[b + OFF_EV_LATCH] & 0xF
    th.smp_dly = data[b + OFF_SMP_DLY] & 0xF
    th.drv_dly = data[b + OFF_DRV_DLY] & 0x3F
    og = data[b + OFF_OE_GATE]
    th.oe_gate_mask = og & 0xF
    th.oe_gate_ev = (og >> 4) & 3
    ar = data[b + OFF_ARB_TRAP]
    th.arb_trap = bool(ar & 1)
    th.arb_vec = (ar >> 1) & 0x7F
    th.events = []
    for i in range(4):
        c = data[b + OFF_EV0_CFG + 2 * i]
        tr = data[b + OFF_EV0_TRAP + 2 * i]
        th.events.append(
            EventCfg(
                kind=c & 0xF,
                pin=(c >> 4) & 3,
                qual=(c >> 6) & 3,
                trap=bool(tr & 1),
                vector=(tr >> 1) & 0x7F,
                latched=bool(th.ev_latch & (1 << i)),
            )
        )
    return th


def enable_ok(th: ThreadCfg) -> bool:
    """Consistency checks at thread enable (CFG-06). False: the enable is
    rejected and the thread's sticky ERR.CFG is set.

    - ENG-09: with the engine clock on, DOUT, DIN and CLK_LP are distinct
      logical pins;
    - §9a: event kinds 9..15 are reserved;
    - EV-06 (0.2.4): no trap on a level kind (0/1).
    """
    if th.clk_en and len({th.dout_lp & 3, th.din_lp & 3, th.clk_lp & 3}) < 3:
        return False
    if any((e.kind & 0xF) > 8 for e in th.events):
        return False
    # Level kinds (0 low, 1 high) cannot be traps: the trap would re-fire every
    # cycle the level holds (req 0.2.4, EV-06).
    if any(e.trap and (e.kind & 0xF) in (0, 1) for e in th.events):
        return False
    # PIN-08: the OE-gate event must be a level kind.
    if th.oe_gate_mask & 0xF and th.events[th.oe_gate_ev & 3].kind not in (0, 1):
        return False
    # ENG-11 / ENG-12: delays below the minimum tick spacing (timer source).
    # Limit (req 0.2.6, G0-5 finding S1): a delayed sample (drive) acts no later
    # than the next sample (drive) tick, where it goes first; with the engine
    # clock those ticks are two ticks apart.
    if th.tick_source == int(TickSource.TIMER):
        # min spacing of sample (drive) ticks: floor(PER), or floor(2 * PER)
        # with the engine clock on (review F4: not 2 * floor(PER)).
        spacing = max(1, (th.per_fp * (2 if th.clk_en else 1)) // 16)
        if (th.smp_dly & 0xF) > spacing or (th.drv_dly & 0x3F) > spacing:
            return False
    return True


def dict_to_thread_cfg(cfg: dict[str, Any]) -> ThreadCfg:
    """Convenience: Machine-style dict → ThreadCfg."""
    th = ThreadCfg()
    pins = cfg.get("pins", [])
    for i, p in enumerate(pins[:4]):
        th.pinmap[i] = int(p.get("physical", i)) & 7
        th.pinmode[i] = int(p.get("mode", PinMode.INPUT)) & 3
        th.pinidle[i] = int(p.get("idle", 1)) & 1
        if p.get("glitch_filter"):
            th.glitch |= 1 << i
    th.dout_lp = int(cfg.get("dout_lp", 0)) & 3
    th.din_lp = int(cfg.get("din_lp", 1)) & 3
    th.clk_lp = int(cfg.get("clk_lp", 2)) & 3
    th.msb_first = bool(cfg.get("msb_first", True))
    th.clk_en = bool(cfg.get("clk_en", False))
    th.cpol = bool(cfg.get("cpol", False))
    th.cpha = bool(cfg.get("cpha", False))
    th.clk_follow = bool(cfg.get("clk_follow", False))
    th.tick_source = int(cfg.get("tick_source", TickSource.TIMER)) & 1
    th.tick_on_rise = bool(cfg.get("tick_on_rise", True))
    th.tick_pin = int(cfg.get("tick_pin", 2)) & 3
    th.miss_policy = int(cfg.get("miss_policy", MissPolicy.FLAG)) & 3
    th.default_byte = int(cfg.get("default_byte", 0xFF)) & 0xFF
    per = cfg.get("per", 8.0)
    th.per_fp = int(round(per * 16)) if isinstance(per, float) else int(per)
    th.phase = int(cfg.get("phase", 0))
    th.start_pc = int(cfg.get("start_pc", 0)) & 0x7F
    th.miss_vec = int(cfg.get("miss_vector", 0)) & 0x7F
    th.smp_dly = int(cfg.get("smp_dly", 0)) & 0xF
    th.drv_dly = int(cfg.get("drv_dly", 0)) & 0x3F
    th.oe_gate_mask = int(cfg.get("oe_gate_mask", 0)) & 0xF
    th.oe_gate_ev = int(cfg.get("oe_gate_ev", 0)) & 3
    th.arb_trap = bool(cfg.get("arb_trap", False))
    th.arb_vec = int(cfg.get("arb_vector", 0)) & 0x7F
    events = cfg.get("events", [])
    th.events = []
    latch = 0
    for i in range(4):
        e = events[i] if i < len(events) else {}
        default_kind = 6 if i == 0 else 1
        lat = bool(e.get("latched", False))
        if lat:
            latch |= 1 << i
        th.events.append(
            EventCfg(
                kind=int(e.get("kind", default_kind)) & 0xF,
                pin=int(e.get("pin", 0)) & 3,
                qual=int(e.get("qual_pin", 0)) & 3,
                trap=bool(e.get("trap", False)),
                vector=int(e.get("vector", 0)) & 0x7F,
                latched=lat,
            )
        )
    th.ev_latch = latch
    return th
