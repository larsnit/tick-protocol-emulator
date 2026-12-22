"""JTAG models (IEEE 1149.1): a TAP device and a probe. Times in clock cycles.

TMS and TDI are sampled on the TCK rise; TDO changes on the TCK fall and is
driven only in Shift-DR and Shift-IR. Independent of tick.jtag: the state
machine here is written as the standard's diagram, not taken from that table.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .harness import at_cycle


def tap_next(s: str, tms: int) -> str:
    if s == "Test-Logic-Reset":
        return s if tms else "Run-Test/Idle"
    if s in ("Run-Test/Idle", "Update-DR", "Update-IR"):
        return "Select-DR" if tms else "Run-Test/Idle"
    if s == "Select-DR":
        return "Select-IR" if tms else "Capture-DR"
    if s == "Select-IR":
        return "Test-Logic-Reset" if tms else "Capture-IR"
    kind, r = s.split("-")
    if kind in ("Capture", "Shift"):
        return f"Exit1-{r}" if tms else f"Shift-{r}"
    if kind == "Exit1":
        return f"Update-{r}" if tms else f"Pause-{r}"
    if kind == "Pause":
        return f"Exit2-{r}" if tms else s
    assert kind == "Exit2"
    return f"Update-{r}" if tms else f"Shift-{r}"


@dataclass
class Tap:
    """One TAP: IDCODE, BYPASS and a read/write data register."""

    idcode: int
    ir_len: int = 4
    ir_id: int = 0b0010
    ir_user: int = 0b1000
    user_len: int = 32
    user: int = 0
    state: str = "Test-Logic-Reset"
    ir: int = 0b0010
    sh: int = 0
    log: list = field(default_factory=list)

    def dr_len(self) -> int:
        return 32 if self.ir == self.ir_id else self.user_len if self.ir == self.ir_user else 1

    def rise(self, tms: int, tdi: int) -> None:
        s = self.state
        if s == "Capture-DR":
            self.sh = {self.ir_id: self.idcode, self.ir_user: self.user}.get(self.ir, 0)
        elif s == "Capture-IR":
            self.sh = 1
        elif s in ("Shift-DR", "Shift-IR"):
            n = self.dr_len() if s == "Shift-DR" else self.ir_len
            self.sh = (self.sh >> 1) | (tdi << (n - 1))
        self.state = tap_next(s, tms)
        if self.state == "Update-IR":
            self.ir = self.sh
        elif self.state == "Update-DR" and self.ir == self.ir_user:
            self.user = self.sh
            self.log.append(self.sh)
        elif self.state == "Test-Logic-Reset":
            self.ir = self.ir_id

    def tdo(self):
        return self.sh & 1 if self.state in ("Shift-DR", "Shift-IR") else None


@dataclass
class TapChain:
    """Device(s) on the bus: taps[0] is nearest TDI. TDO changes ``t_co`` after
    the TCK fall."""

    tck: int
    tms: int
    tdi: int
    tdo: int
    taps: list
    t_co: float = 1.0
    phase: float = 0.0
    problems: list = field(default_factory=list)
    rises: list = field(default_factory=list)
    _p: list | None = None
    _pend: list = field(default_factory=list)
    _out: object = None
    _links: list = field(default_factory=list)

    def __post_init__(self):
        self._links = [None] * len(self.taps)

    def drive(self, c):
        while self._pend and self._pend[0][0] <= c:
            self._out = self._pend.pop(0)[1]
        return {} if self._out is None else {self.tdo: self._out}

    def observe(self, c, level, out, oe):
        p = self._p or level
        up = p[self.tck] == 0 and level[self.tck] == 1
        down = p[self.tck] == 1 and level[self.tck] == 0
        if up:
            self.rises.append(c)
            for pin, name in ((self.tms, "TMS"), (self.tdi, "TDI")):
                if p[pin] != level[pin]:
                    self.problems.append((c, f"{name} changes on the TCK rise"))
            tdi = p[self.tdi]
            for k, t in enumerate(self.taps):
                link = self._links[k]
                t.rise(p[self.tms], tdi)
                tdi = 1 if link is None else link
        elif level[self.tck] == 1 and (p[self.tms] != level[self.tms] or
                                       p[self.tdi] != level[self.tdi]):
            self.problems.append((c, "TMS or TDI changes while TCK is high"))
        if down:
            self._links = [t.tdo() for t in self.taps]
            self._pend.append((at_cycle(c + self.t_co, self.phase), self._links[-1]))
        self._p = list(level)


def build_opencores_tap(tap_dir, out_dir):
    """Verilate freecores/jtag tap/rtl/verilog (LGPL, not in this repository)
    into a library with one entry point."""
    import subprocess
    from pathlib import Path

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "timescale.v").write_text("`timescale 1ns/10ps\n")
    (out / "w.cpp").write_text(
        '#include "Vtap_top.h"\n#include "verilated.h"\n'
        "double sc_time_stamp() { return 0; }\nstatic Vtap_top* t;\n"
        'extern "C" int tap_eval(int tck, int tms, int tdi, int trst) {\n'
        "  if (!t) t = new Vtap_top;\n"
        "  t->tck_pad_i = tck; t->tms_pad_i = tms; t->tdi_pad_i = tdi; t->trst_pad_i = trst;\n"
        "  t->eval(); return t->tdo_pad_o | (t->tdo_padoe_o << 1); }\n")
    subprocess.run(["verilator", "--cc", "--build", "--no-timing", "-Wno-fatal", "-Wno-lint",
                    "-Wno-STMTDLY", "--top-module", "tap_top", "-CFLAGS", "-fPIC", "--Mdir", str(out / "obj"),
                    f"-I{out}", f"-I{tap_dir}", str(Path(tap_dir) / "tap_top.v")],
                   check=True, capture_output=True)
    root = subprocess.run(["verilator", "--getenv", "VERILATOR_ROOT"], check=True,
                          capture_output=True, text=True).stdout.strip()
    lib = out / "libtap.so"
    subprocess.run(["g++", "-std=c++17", "-shared", "-fPIC", f"-I{out}/obj", f"-I{root}/include",
                    str(out / "w.cpp"), str(out / "obj/Vtap_top__ALL.a"),
                    str(out / "obj/libverilated.a"), "-pthread", "-o", str(lib)], check=True)
    return lib


class RtlTap:
    """A TAP simulated from someone else's Verilog, on the bus. It gets one
    TRST pulse at power-up."""

    def __init__(self, lib, tck, tms, tdi, tdo, t_co=1.0, phase=0.0):
        import ctypes

        self.f = ctypes.CDLL(str(lib)).tap_eval
        self.pins, self.tdo, self.t_co, self.phase = (tck, tms, tdi), tdo, t_co, phase
        self.f(0, 1, 1, 0)
        self.f(0, 1, 1, 1)
        self.f(0, 1, 1, 0)
        self._last, self._pend, self._out = 0, [], 0

    def drive(self, c):
        while self._pend and self._pend[0][0] <= c:
            self._out = self._pend.pop(0)[1]
        return {self.tdo: self._out & 1} if self._out & 2 else {}

    def observe(self, c, level, out, oe):
        v = self.f(*(level[p] for p in self.pins), 0)
        if v != self._last:
            self._pend.append((at_cycle(c + self.t_co, self.phase), v))
            self._last = v


@dataclass
class Probe:
    """Drives TCK, TMS, TDI with half period ``half``; TMS/TDI change at the TCK
    fall, TDO is sampled at the rise. ``seq``: (tms, tdi) per clock."""

    tck: int
    tms: int
    tdi: int
    tdo: int
    half: float
    seq: list
    start: float = 60.0
    phase: float = 0.0
    tdo_seen: list = field(default_factory=list)  # (level, driven) per clock
    _sched: dict = field(default_factory=dict)
    _lv: dict = field(default_factory=dict)
    _smp: set = field(default_factory=set)

    def __post_init__(self):
        self._lv = {self.tck: 0, self.tms: 1, self.tdi: 1}
        t = self.start
        for tms, tdi in self.seq:
            for x, p, v in ((t, self.tms, tms), (t, self.tdi, tdi), (t + self.half, self.tck, 1),
                            (t + 2 * self.half, self.tck, 0)):
                self._sched.setdefault(at_cycle(x, self.phase), []).append((p, v))
            self._smp.add(at_cycle(t + self.half, self.phase))
            t += 2 * self.half
        self.end = t

    def drive(self, c):
        for p, v in self._sched.get(c, []):
            self._lv[p] = v
        return dict(self._lv)

    def observe(self, c, level, out, oe):
        if c in self._smp:
            self.tdo_seen.append((level[self.tdo], bool(oe[self.tdo])))
