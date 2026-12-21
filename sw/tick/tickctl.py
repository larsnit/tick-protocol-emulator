"""tickctl: assemble a Tick v2 program and drive the chip from a PC.

    python -m tick.tickctl --port /dev/ttyACM0 info
    python -m tick.tickctl --port /dev/ttyACM0 load uart_tx uart_rx -p baud=115200 \\
        --send 0:hello --recv 1 --wait 0.5
    python -m tick.tickctl --sim --loopback 0:4 load uart_tx uart_rx -p baud=1e6 \\
        --send 0:hello --recv 1 --wait 0.0002
    python -m tick.tickctl asm spi_controller -p per=5

``--port``: the RP2350 demo board running sw/host/rp2350/tick_bridge.py (the
tool starts it). ``--sim``: the ISS instead of a chip (tick.host2_model);
``--loopback A:B`` then wires pad A's output to pad B's input (on the board,
use a jumper). ``--clock`` is the chip clock: the board sets it, and program
headers compute their timing from it (``f``), so the two always agree.

Options before the command (--port, --sim, --clock, --loopback, ...) are
global. Data arguments: ``0:hello`` sends the text to thread 0; ``0:x:48656c`` sends hex.
"""

from __future__ import annotations

import argparse
import sys
import time

from . import host2 as H
from .program2 import F_CLK_DEFAULT, build


def _num(s: str):
    s = s.strip()
    if s.lower() in ("true", "false"):
        return s.lower() == "true"
    try:
        return int(s, 0)
    except ValueError:
        return float(s)


def _params(items) -> dict:
    out = {}
    for it in items or []:
        k, _, v = it.partition("=")
        if not _:
            raise SystemExit(f"parameter {it!r}: use key=value")
        out[k.strip()] = _num(v)
    return out


def _data(arg: str):
    t, _, rest = arg.partition(":")
    if not _ or t not in ("0", "1"):
        raise SystemExit(f"{arg!r}: use THREAD:text or THREAD:x:hex")
    if rest.startswith("x:"):
        return int(t), bytes.fromhex(rest[2:])
    return int(t), rest.encode().decode("unicode_escape").encode("latin-1")


class Session:
    """A host plus a way to let time pass (wall clock or ISS cycles)."""

    def __init__(self, args) -> None:
        self.args = args
        self.f_clk = args.clock
        if args.sim:
            from .assembler import Image
            from .host2_model import ModelTransport
            from .iss2 import IMEM_WORDS, Chip

            raw = bytearray(H.CFG_BYTES)
            for b in H.THREAD_BASE:
                raw[b + 0x09] = 0x80              # CFG-04: PER = 8.0
            self.chip = Chip(Image(words=[0] * IMEM_WORDS, symbols={}), raw)
            loops = [tuple(int(x) for x in s.split(":")) for s in args.loopback or []]

            def pads(chip):
                lv = [1] * 8
                out, oe = chip.pad_out, chip.pad_oe
                for a, b in loops:
                    lv[b] = out[a] if oe[a] else 1
                return lv

            self.mt = ModelTransport(self.chip, cycles_per_byte=args.sim_cycles_per_byte,
                                     on_step=pads)
            self.host = H.TickHost(self.mt)
        else:
            if not args.port:
                raise SystemExit("give --port DEVICE (the demo board) or --sim")
            from .host2_serial import SerialTransport

            tr = SerialTransport.open(args.port, clock_hz=args.clock, project=args.project,
                                      half_us=args.half_us, reset=not args.no_reset)
            self.host = H.TickHost(tr)

    def wait(self, seconds: float) -> None:
        if self.args.sim:
            self.mt.step(int(seconds * self.f_clk))
        else:
            time.sleep(seconds)


def _print_regs(h: H.TickHost) -> None:
    regs = h.cfg_read(0, 8)
    print(f"ID       0x{regs[H.REG_ID]:02x}" + ("  (Tick v2)" if regs[H.REG_ID] == H.ID_V2 else ""))
    print(f"STATUS   {H.status_str(h.last_status)}")
    print(f"ENABLE   0b{regs[H.REG_ENABLE] & 3:02b}   CTRL 0x{regs[H.REG_CTRL]:02x}")
    print(f"TX_FREE  T0 {regs[2]}  T1 {regs[6]}    RX_COUNT T0 {regs[3]}  T1 {regs[7]}")
    print(f"LINKERR  {H.linkerr_str(regs[H.REG_LINKERR])}")


def _fmt_entries(entries) -> str:
    data = bytes(d for t, d in entries if t == H.TAG_DATA)
    tags = " ".join(f"{H.TAG_NAMES[t]}:{d:02x}" for t, d in entries)
    return f"{tags}\n  data as text: {data!r}"


def cmd_info(s: Session) -> None:
    s.host.probe()
    _print_regs(s.host)


def cmd_asm(args) -> None:
    p = build(args.t0, args.t1, _params(args.param), f_clk=args.clock)
    print(f"{len(p.words)} words; t0_start {p.image.symbols['t0_start']}, "
          f"t1_start {p.image.symbols['t1_start']}; enable mask 0b{p.enable_mask():02b}")
    for a in range(0, len(p.words), 8):
        print(f"  {a:3d}: " + " ".join(f"{w:04x}" for w in p.words[a:a + 8]))
    cfg = p.cfg_bytes()
    for t, base in enumerate(H.THREAD_BASE):
        print(f"thread {t} cfg @0x{base:02x}: " + cfg[base:base + H.THREAD_BYTES].hex(" "))


def cmd_load(s: Session) -> None:
    a = s.args
    h = s.host
    h.probe()
    p = build(a.t0, a.t1, _params(a.param), f_clk=s.f_clk)
    preload = {}
    for item in a.preload or []:
        t, d = _data(item)
        preload[t] = d
    dmem = bytes.fromhex(a.dmem) if a.dmem else None
    st = h.load(p.words, p.cfg_bytes(), dmem=dmem, enable=p.enable_mask(), preload=preload,
                start=not a.no_start, check_err=not a.allow_err)
    print(f"loaded {len(p.words)} words, threads 0b{p.enable_mask():02b}, STATUS {H.status_str(st)}")
    _traffic(s)


def _traffic(s: Session) -> None:
    a = s.args
    h = s.host
    for item in a.send or []:
        t, d = _data(item)
        h.send(t, d, last=a.last, wait=lambda: s.wait(0.001))
        print(f"sent {len(d)} bytes to T{t}")
    if a.recv is not None:
        s.wait(a.wait)
        for t in a.recv:
            got = []
            for _ in range(64):
                e = h.recv(t)
                if not e:
                    break
                got += e
            print(f"T{t}: {len(got)} entries  {_fmt_entries(got)}")
    st = h.nop()
    if st & (H.ST_ERR | H.ST_LINKERR):
        print(f"note: STATUS {H.status_str(st)}; LINKERR {H.linkerr_str(h.linkerr())}")


def cmd_io(s: Session) -> None:
    s.host.probe()
    _traffic(s)


def cmd_stop(s: Session) -> None:
    s.host.halt()
    print("stopped: RUN 0, threads disabled, LINKERR cleared")


def cmd_dump(s: Session) -> None:
    h = s.host
    h.probe()
    _print_regs(h)
    for t, base in enumerate(H.THREAD_BASE):
        print(f"thread {t} cfg @0x{base:02x}: " + h.read_cfg_block(t).hex(" "))
    if h.get_enable() == 0:
        w = h.imem_read(0, H.IMEM_WORDS)
        for a0 in range(0, H.IMEM_WORDS, 16):
            print(f"  imem {a0:3d}: " + " ".join(f"{x:04x}" for x in w[a0:a0 + 16]))
        print("  dmem: " + h.dmem_read(0, H.DMEM_BYTES).hex(" "))
    else:
        print("(IMEM/DMEM are readable only while both threads are disabled: tickctl stop)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tickctl", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="serial device of the demo board (e.g. /dev/ttyACM0, COM5)")
    ap.add_argument("--sim", action="store_true", help="use the ISS instead of a chip")
    ap.add_argument("--clock", type=float, default=F_CLK_DEFAULT, help="chip clock in Hz (default 50e6)")
    ap.add_argument("--project", default="tt_um_larsnitschke_tick", help="Tiny Tapeout project to select")
    ap.add_argument("--half-us", type=int, default=0, help="extra SCLK half-period delay on the board (µs)")
    ap.add_argument("--no-reset", action="store_true", help="do not pulse the project reset on connect")
    ap.add_argument("--loopback", action="append", metavar="A:B", help="--sim: pad A output drives pad B")
    ap.add_argument("--sim-cycles-per-byte", type=int, default=64, help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def traffic(p):
        p.add_argument("--send", action="append", metavar="T:DATA", help="send to thread T (repeatable)")
        p.add_argument("--last", action="store_true", help="mark the final byte of each --send with LAST")
        p.add_argument("--recv", type=int, action="append", metavar="T", help="print what thread T pushed")
        p.add_argument("--wait", type=float, default=0.1, help="seconds before --recv (sim: chip time)")

    sub.add_parser("info", help="probe the chip, show ID, STATUS and shared registers")
    p = sub.add_parser("asm", help="assemble and show words + configuration (no chip)")
    p.add_argument("t0")
    p.add_argument("t1", nargs="?")
    p.add_argument("-p", "--param", action="append", metavar="K=V")
    p = sub.add_parser("load", help="load program(s) from sw/programs/v2 or .asm files and start them")
    p.add_argument("t0", help="thread 0 program ('-' for none)")
    p.add_argument("t1", nargs="?", help="thread 1 program")
    p.add_argument("-p", "--param", action="append", metavar="K=V", help="header parameter, e.g. baud=115200")
    p.add_argument("--dmem", help="DMEM contents from address 0, hex")
    p.add_argument("--preload", action="append", metavar="T:DATA", help="push before the threads start")
    p.add_argument("--no-start", action="store_true")
    p.add_argument("--allow-err", action="store_true", help="do not fail if ERR is set right after start")
    traffic(p)
    p = sub.add_parser("io", help="send / receive with the running program")
    traffic(p)
    sub.add_parser("stop", help="RUN off, threads disabled")
    sub.add_parser("dump", help="registers, configuration, IMEM and DMEM (when stopped)")

    args = ap.parse_args(argv)
    if args.cmd == "asm":
        cmd_asm(args)
        return 0
    if getattr(args, "t0", None) == "-":
        args.t0 = None
    try:
        s = Session(args)
        {"info": cmd_info, "load": cmd_load, "io": cmd_io, "stop": cmd_stop, "dump": cmd_dump}[args.cmd](s)
    except H.TickError as e:
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
