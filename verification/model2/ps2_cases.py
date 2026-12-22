"""PS/2 cases shared by the ISS tests and the full-chip RTL tests: each takes
``mk(image, cfg)`` -> chip. Clock ``f`` is a parameter: PS/2 is slow, so most
cases run at 2 MHz (25 times fewer cycles between bus edges than on the board,
which is the harder case for the program); one runs at 50 MHz."""

import random

from tick.isa import PushTag

from progs import build
from verification.bus.harness import Bench, Host
from verification.bus.ps2 import Ps2Device, Ps2Host, frame_bits

F = 2e6


def words(h):
    return [(t, d) for _c, t, d in h.rx]


def host_bench(mk, f=F, cmds=(), **dev):
    img, cfg = build("ps2_host", None, {"f": f})
    chip = mk(img, cfg)
    chip.enable, chip.run = [True, False], True
    h = Host(chip, 0)
    h.send(list(cmds))
    d = Ps2Device(clk=1, data=0, us=f / 1e6, **dev)
    return Bench(chip, [d], [h], rise={0: 1, 1: 1}), h, d


def dev_bench(mk, f=F, codes=(), **kw):
    img, cfg = build(None, "ps2_device", {"f": f})
    chip = mk(img, cfg)
    chip.enable, chip.run = [False, True], True
    h = Host(chip, 1)
    h.send(list(codes))
    p = Ps2Host(clk=5, data=4, us=f / 1e6, **kw)
    return Bench(chip, [p], [h], rise={4: 1, 5: 1}), h, p


def us(b, n, f=F):
    b.step(int(n * f / 1e6))


def host_receives(mk, half_us, f=F, n=6, seed=1):
    data = [0x00, 0xFF, 0x1C, *random.Random(seed).sample(range(256), 8)][:n]
    b, h, d = host_bench(mk, f, half_us=half_us, script=[(frame_bits(x), 11) for x in data])
    us(b, 300 + n * (22 * half_us + 320) + 200, f)
    assert words(h) == [(PushTag.DATA, x) for x in data]
    assert not d.problems


def host_errors(mk):
    s = [(frame_bits(0x1C, bad_parity=True), 11), (frame_bits(0x1C, bad_stop=True), 11),
         (frame_bits(0x55), 6), (frame_bits(0x5A), 11)]
    b, h, _d = host_bench(mk, script=s)
    us(b, 6000)
    assert [t for t, _ in words(h)] == [PushTag.ERR] * 3 + [PushTag.DATA]
    assert words(h)[-1][1] == 0x5A


def host_sends(mk, half_us=40.0, f=F, cmds=(0xED, 0x02, 0xFF, 0x00), respond_us=1000.0):
    b, h, d = host_bench(mk, f, cmds=cmds, half_us=half_us, respond_us=respond_us)
    us(b, 300 + len(cmds) * (respond_us + 24 * half_us + 400), f)
    assert d.commands == [frame_bits(x)[1:] for x in cmds]
    assert words(h) == [(PushTag.EVT, h_) for h_ in [w[1] for w in words(h)]]
    assert len(h.rx) == len(cmds)
    assert not d.problems
    assert min(d.inhibits) >= 100, d.inhibits


def host_no_device(mk):
    b, h, _d = host_bench(mk, cmds=[0xED], respond_us=10**9)
    us(b, 17500)
    assert [t for t, _ in words(h)] == [PushTag.ERR]


def host_no_ack(mk):
    b, h, _d = host_bench(mk, cmds=[0xED], ack=False)
    us(b, 3500)
    assert [t for t, _ in words(h)] == [PushTag.ERR]


def device_sends(mk, f=F, n=6):
    data = [0x00, 0xFF, 0x1C, 0xF0, 0x55, 0xAB][:n]
    b, h, p = dev_bench(mk, f, codes=data)
    us(b, 200 + n * 1100, f)
    assert p.received == [frame_bits(x) for x in data]
    assert not p.problems
    assert words(h) == [(PushTag.EVT, x) for x in data]
    assert 60 <= min(p.periods) and max(p.periods) <= 100


def device_receives(mk, f=F, cmds=(0xED, 0x02, 0xFF, 0x00)):
    s = [("wait", 100)]
    for x in cmds:
        s += [("send", x), ("wait", 200)]
    b, h, p = dev_bench(mk, f, script=s)
    us(b, len(cmds) * 1700 + 300, f)
    assert p.acks == [True] * len(cmds)
    assert words(h) == [(PushTag.DATA, x) for x in cmds]
    assert not p.problems


def device_bad_parity(mk):
    b, h, _p = dev_bench(mk, script=[("wait", 50), ("send", 0xED)], bad_parity=True)
    us(b, 1800)
    assert words(h) == [(PushTag.ERR, 0xED)]


def device_inhibited(mk, after):
    b, h, p = dev_bench(mk, codes=[0x1C, 0x32], script=[("inhibit", after, 150)])
    us(b, 4200)
    assert p.received == [frame_bits(0x1C), frame_bits(0x32)]
    assert words(h) == [(PushTag.EVT, 0x1C), (PushTag.EVT, 0x32)]


def device_interrupted_by_command(mk):
    """The PC cuts a scan code short to send a command: command first, then
    the whole scan code again."""
    b, h, p = dev_bench(mk, codes=[0x1C], script=[("inhibit", 4, 1), ("send", 0xF4)])
    us(b, 5000)
    assert p.acks == [True]
    assert p.received[-1] == frame_bits(0x1C) and len(p.received) == 1
    assert words(h) == [(PushTag.DATA, 0xF4), (PushTag.EVT, 0x1C)]


def two_ports(mk):
    """Keyboard and mouse: both threads run one copy of ps2_host (two copies
    would not fit in 128 words), with their own pins. Both ways at once."""
    from conftest import make_cfg
    from progs import source, thread_cfg
    from tick.assembler import link_threads

    img = link_threads([source("ps2_host")])
    c = [thread_cfg("ps2_host", 0, img.symbols, {"f": F, "data_pad": 4 * t, "clk_pad": 4 * t + 1})
         for t in (0, 1)]
    s = img.symbols["t0_start"]
    chip = mk(img, make_cfg(t0=c[0], t1=c[1], start0=s, start1=s))
    chip.enable, chip.run = [True, True], True
    hs = [Host(chip, t) for t in (0, 1)]
    hs[1].send([0xF4])
    a, z = [0x1C, 0xF0, 0x1C], [0x08, 0x05, 0xFB]
    k = Ps2Device(clk=1, data=0, us=F / 1e6, half_us=33.0, script=[(frame_bits(x), 11) for x in a])
    m = Ps2Device(clk=5, data=4, us=F / 1e6, half_us=45.0, script=[(frame_bits(x), 11) for x in z],
                  start_us=600.0)
    b = Bench(chip, [k, m], hs, rise={p: 1 for p in (0, 1, 4, 5)})
    us(b, 7200)     # command answered at 1.6 ms, then three frames of 1.3 ms
    assert words(hs[0]) == [(PushTag.DATA, x) for x in a]
    assert m.commands == [frame_bits(0xF4)[1:]]
    assert words(hs[1]) == [(PushTag.EVT, words(hs[1])[0][1])] + [(PushTag.DATA, x) for x in z]
    assert not k.problems and not m.problems


def host_beside_jtag(mk):
    """PS/2 host on thread 0 while thread 1 is a JTAG probe (124 of 128 words)."""
    import jtag_cases as J
    from verification.bus.jtag import Tap, TapChain

    img, cfg = build("ps2_host", "jtag_controller", {"f": F})
    chip = mk(img, cfg)
    chip.enable, chip.run = [True, True], True
    hp, hj = Host(chip, 0), J.CmdHost(chip, 1)
    codes = [0x1C, 0xF0, 0x1C]
    k = Ps2Device(clk=1, data=0, us=F / 1e6, script=[(frame_bits(x), 11) for x in codes])
    tap = Tap(0x149511C3)
    d = TapChain(tck=6, tms=7, tdi=4, tdo=5, taps=[tap], phase=0.6)
    b = Bench(chip, [k, d], [hp, hj], rise={0: 1, 1: 1})
    hj.tx += J.walk(J.RESET)
    n = 0
    while len(hp.rx) < 3:
        assert J.val(J.dr(b, hj, [0] * 32)) == 0x149511C3
        n += 1
        assert n < 100
    assert words(hp) == [(PushTag.DATA, x) for x in codes]
    assert n > 3 and not d.problems and not k.problems


def chip_to_chip():
    """One ISS chip as keyboard, one as PC, on the same two wires (ISS only)."""
    from tick.iss2 import Chip

    ia, ca = build("ps2_host", None, {"f": F})
    ib, cb = build(None, "ps2_device", {"f": F})
    a, z = Chip(ia, ca), Chip(ib, cb)
    a.enable, a.run, z.enable, z.run = [True, False], True, [False, True], True
    ha, hz = Host(a, 0), Host(z, 1)
    hz.send([0x1C, 0x32])
    for c in range(int(6000 * F / 1e6)):
        if c == int(2600 * F / 1e6):
            ha.send([0xED])
        low = [any(ch.pad_oe[p] and not ch.pad_out[p] for ch, p in ((a, q), (z, q + 4)))
               for q in (0, 1)]
        ln = [int(not x) for x in low]
        ha.service(), hz.service()
        a.step([ln[0], ln[1], 1, 1, 1, 1, 1, 1])
        z.step([1, 1, 1, 1, ln[0], ln[1], 1, 1])
    assert words(ha)[:2] == [(PushTag.DATA, 0x1C), (PushTag.DATA, 0x32)]
    assert words(ha)[2][0] == PushTag.EVT and len(ha.rx) == 3
    assert words(hz) == [(PushTag.EVT, 0x1C), (PushTag.EVT, 0x32), (PushTag.DATA, 0xED)]
