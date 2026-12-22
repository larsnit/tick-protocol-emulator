"""JTAG cases shared by the ISS tests and the full-chip RTL tests."""

import random
from dataclasses import dataclass

from tick.isa import PushTag
from tick.jtag import jtag_target_dmem, shift, tdo_bits, walk

from progs import build
from verification.bus.harness import Bench, Host
from verification.bus.jtag import Probe, Tap, TapChain, tap_next


@dataclass
class CmdHost(Host):
    """Host that can also push CMD entries: tx holds (byte, last, cmd)."""

    def service(self) -> None:
        if self.tx and len(self.chip.fifos.h2t[self.t].entries) < 8:
            b, last, cmd = self.tx.pop(0)
            self.chip.host_push(self.t, b, last=last, cmd=cmd)
        head = self.chip.host_pull(self.t)
        if head is not None:
            self.rx.append((self.chip.cycle, *head))


def bits(v, n):
    return [(v >> i) & 1 for i in range(n)]


def val(b):
    return sum(x << i for i, x in enumerate(b))


RESET, TO_SHIFT_IR, TO_SHIFT_DR, TO_IDLE = "111110", "1100", "100", "10"


def ctl_bench(mk, taps, per=5.0, smp_dly=0, t_co=1.0, phase=0.3, device=None, t=0):
    img, cfg = build(*(("jtag_controller", None) if t == 0 else (None, "jtag_controller")),
                     {"per": per, "smp_dly": smp_dly})
    chip = mk(img, cfg)
    chip.enable, chip.run = [t == 0, t == 1], True
    h = CmdHost(chip, t)
    d = device or TapChain(tck=4 * t + 2, tms=4 * t + 3, tdi=4 * t, tdo=4 * t + 1, taps=taps,
                           t_co=t_co, phase=phase)
    return Bench(chip, [d], [h]), h, d


def scan(b, h, sent, limit=60000):
    """Shift ``sent`` from Shift-xR to Run-Test/Idle; returns the TDO bits."""
    h.rx.clear()
    n = (len(sent) + 7) // 8
    h.tx += shift(sent) + walk(TO_IDLE)
    b.run_until(lambda: len(h.rx) >= n and not h.tx, limit)
    assert [t for _c, t, _d in h.rx] == [PushTag.DATA] * (n - 1) + [PushTag.EOF]
    return tdo_bits([(t, d) for _c, t, d in h.rx], len(sent))


def ir(b, h, v, n=4):
    h.tx += walk(TO_SHIFT_IR)
    return scan(b, h, bits(v, n))


def dr(b, h, sent):
    h.tx += walk(TO_SHIFT_DR)
    return scan(b, h, sent)


def controller_single(mk, per=5.0, smp_dly=0, seed=1, t_co=1.0, t=0):
    rnd = random.Random(seed)
    tap = Tap(0x149511C3)
    b, h, d = ctl_bench(mk, [tap], per, smp_dly, t_co, phase=rnd.random(), t=t)
    h.tx += walk(RESET)
    assert val(dr(b, h, [0] * 32)) == 0x149511C3
    assert ir(b, h, 0b1000)[:2] == [1, 0]
    words = [rnd.randrange(2**32) for _ in range(3)]
    old = 0
    for w in words:
        assert val(dr(b, h, bits(w, 32))) == old
        old = w
    b.step(int(12 * per) + 120)       # the walk to Update-DR is still on the wire
    assert tap.log == words
    ir(b, h, 0b1111)
    for n in (1, 2, 7, 8, 9, 23, 40):
        s = [rnd.randrange(2) for _ in range(n)]
        assert dr(b, h, s) == [0] + s[:-1], f"BYPASS, {n} bits"
    b.step(int(12 * per) + 60)
    assert tap.state == "Run-Test/Idle"
    assert not d.problems
    return b, h, d


def controller_chain(mk):
    """Two devices with different IR lengths in one chain."""
    a, z = Tap(0x149511C3), Tap(0x1BA00477, ir_len=5, ir_id=0b1110, ir_user=0b0101, user_len=16,
                                ir=0b1110)
    b, h, d = ctl_bench(mk, [a, z])
    h.tx += walk(RESET)
    got = val(dr(b, h, [0] * 64))
    assert got == 0x149511C3 << 32 | 0x1BA00477
    ir(b, h, 0b1111 << 5 | 0b0101, 9)           # near device BYPASS, far one USER
    dr(b, h, bits(0xBEEF, 16) + [0])
    b.step(180)
    assert z.log == [0xBEEF]
    assert not d.problems


def controller_opencores(mk, lib, per=5.0, smp_dly=0, t_co=1.0):
    """Against the OpenCores tap_top.v, simulated from its own Verilog."""
    from verification.bus.jtag import RtlTap
    d = RtlTap(lib, tck=2, tms=3, tdi=0, tdo=1, t_co=t_co, phase=0.4)
    b, h, _ = ctl_bench(mk, [], per, smp_dly, device=d)
    h.tx += walk(RESET)
    assert val(dr(b, h, [0] * 32)) == 0x149511C3
    assert val(ir(b, h, 0b1111)) == 0b0101      # its fixed Capture-IR value
    s = [random.Random(9).randrange(2) for _ in range(29)]
    assert dr(b, h, s) == [0] + s[:-1]
    assert val(ir(b, h, 0b0010)) == 0b0101
    assert val(dr(b, h, [1] * 32)) == 0x149511C3


def controller_tck_pattern(mk, per, smp_dly, nbytes=8):
    """TCK half periods inside full bytes, with the FIFO filled in advance."""
    tap = Tap(0x149511C3)
    b, h, d = ctl_bench(mk, [tap], per, smp_dly)
    h.tx += walk(RESET) + walk(TO_SHIFT_DR)
    b.run_until(lambda: not h.tx, 20000)
    b.step(400)
    d.rises.clear()
    s = [random.Random(4).randrange(2) for _ in range(8 * nbytes)]
    got = scan(b, h, s)
    assert val(got[:32]) == 0x149511C3 and got[32:] == s[:-32]
    r = d.rises[:8 * (nbytes - 1)]
    return [y - x for x, y in zip(r, r[1:])]


# -- chip = target ---------------------------------------------------------------------

IDCODE = 0x2C0DE5A1 | 1


def seq_ir(v, n=4):
    return [(int(x), 1) for x in TO_SHIFT_IR] + _sh(bits(v, n)) + [(1, 1), (0, 1)]


def _sh(b, pause=None):
    out = []
    for i, x in enumerate(b):
        stop = pause is not None and i == pause
        out.append((int(i == len(b) - 1 or stop), x))
        if stop:
            out += [(0, 1), (0, 1), (1, 1), (0, 1)]   # Pause, Pause, Exit2, Shift
    return out


def seq_dr(b, pause=None):
    return [(int(x), 1) for x in TO_SHIFT_DR] + _sh(b, pause) + [(1, 1), (0, 1)]


def shift_bits(seq, seen):
    """TDO in each Shift state, one list per scan; TDO must be driven exactly
    in the Shift states. The probe's own view of the state machine."""
    s, scans = "Test-Logic-Reset", []
    for (tms, _tdi), (lv, oe) in zip(seq, seen):
        assert oe == (s in ("Shift-DR", "Shift-IR")), f"TDO driven = {oe} in {s}"
        if s.startswith("Shift"):
            scans[-1].append(lv)
        if s.startswith("Capture"):
            scans.append([])
        s = tap_next(s, tms)
    return scans


def target(mk, half, seed=1, t=0):
    rnd = random.Random(seed)
    img, cfg = build(*(("jtag_target", None) if t == 0 else (None, "jtag_target")))
    chip = mk(img, cfg)
    table = jtag_target_dmem(IDCODE)
    if hasattr(chip, "_blocking"):
        chip._blocking(lambda bb: bb.dmem_write(0, table))
    else:
        chip.dmem[:] = bytes(table)
    reply, cmd = rnd.randrange(256), rnd.randrange(256)
    chip.enable, chip.run = [t == 0, t == 1], True
    h = Host(chip, t)
    h.send([reply])
    r = [rnd.randrange(2) for _ in range(70)]
    seq = ([(1, 1)] * 5 + [(0, 1)] * 2
           + seq_dr(r)                                 # IDCODE, then TDI 32 clocks later
           + seq_ir(0b1111) + seq_dr(r[:20])           # BYPASS
           + seq_ir(0b0010) + seq_dr(bits(cmd, 8), pause=2)
           + seq_dr(bits(0x3C, 8))                      # USER again, nothing from the host
           + seq_ir(0b0001) + seq_dr([0] * 32)
           + seq_ir(0b1111) + [(1, 1)] * 5 + [(0, 1)] + seq_dr([1] * 32) + [(0, 1)] * 3)
    p = Probe(tck=4 * t + 2, tms=4 * t + 3, tdi=4 * t + 1, tdo=4 * t, half=half, seq=seq,
              start=300 if t == 0 else 600, phase=rnd.random())
    b = Bench(chip, [p], [h])
    b.step(int(p.end) + 100)
    s = shift_bits(seq, p.tdo_seen)
    if mk.__name__ != "Chip":
        b.step(600)
    assert val(s[0][:32]) == IDCODE and s[0][32:] == r[:-32]
    assert s[1][:2] == [1, 0]
    assert s[2] == [0] + r[:19]
    # the pause splits this scan's bits, not the scan: TDO continues where it was
    assert val(s[4]) == reply
    assert val(s[5]) == 0
    assert val(s[7]) == IDCODE and val(s[9]) == IDCODE
    assert [(tt, d) for _c, tt, d in h.rx] == [(PushTag.DATA, cmd), (PushTag.DATA, 0x3C)]
