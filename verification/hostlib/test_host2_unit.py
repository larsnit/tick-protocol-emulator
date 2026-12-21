"""Gate 5: host library unit checks (no RTL simulation).

* The encoders of tick.host2 produce exactly the bytes of the gate 3 bench's
  SPI host methods (rtl2/shadow/chip.py), which 18 full-chip tests and 9 mutants
  checked against what the RTL decodes.
* Read decoding, the live-chip check, range checks, chunking, flow control.
* tick.program2 builds the same IMEM words and configuration bytes as the
  model tests' loader (verification/model2/progs.py) for every example.
* host2.py and the board bridge run under MicroPython (if installed).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tick import host2 as H
from tick.program2 import PROGRAMS_V2, build

from rtl2.shadow.chip import ChipBench

ROOT = Path(__file__).resolve().parents[2]


class _Sent(Exception):
    pass


def _bench_bytes(method, *args, **kw):
    """The tx bytes ChipBench.<method> sends (its xfer intercepted)."""
    b = ChipBench.__new__(ChipBench)
    sent = []

    def xfer(tx, bits=None):
        sent.append(list(tx))
        raise _Sent

    b.xfer = xfer
    with pytest.raises(_Sent):
        getattr(b, method)(*args, **kw)
    return bytes(sent[0])


@pytest.mark.parametrize("case", [
    ("nop", (), H.enc_nop, ()),
    ("cfg_write", (0x12, [1, 2, 3]), H.enc_cfg_write, (0x12, [1, 2, 3])),
    ("cfg_read", (0x30, 5), H.enc_cfg_read, (0x30, 5)),
    ("imem_write", (7, [0x1234, 0xABCD]), H.enc_imem_write, (7, [0x1234, 0xABCD])),
    ("imem_read", (100, 3), H.enc_imem_read, (100, 3)),
    ("dmem_write", (60, [9, 8, 7, 6]), H.enc_dmem_write, (60, [9, 8, 7, 6])),
    ("dmem_read", (5, 4), H.enc_dmem_read, (5, 4)),
    ("pull", (0, 3), H.enc_pull, (0, 3)),
    ("pull", (1, 1), H.enc_pull, (1, 1)),
])
def test_encoders_match_gate3_bench(case):
    meth, bargs, enc, hargs = case
    assert enc(*hargs) == _bench_bytes(meth, *bargs)


@pytest.mark.parametrize("t,cmd,last", [(t, c, l) for t in (0, 1) for c in (0, 1) for l in (0, 1)])
def test_push_encoding_matches_gate3_bench(t, cmd, last):
    data = [0x11, 0x22, 0x33]
    assert H.enc_push(t, data, bool(cmd), bool(last)) == \
        _bench_bytes("push", t, data, cmd=bool(cmd), last=bool(last))


class Fake:
    """Scripted transport: answers with STATUS 0x01 and a canned reply."""

    def __init__(self, replies=None, status=0x01):
        self.sent = []
        self.replies = list(replies or [])
        self.status = status

    def xfer(self, tx):
        self.sent.append(bytes(tx))
        body = self.replies.pop(0) if self.replies else b""
        rx = bytes([self.status]) + bytes(body)
        return (rx + bytes(len(tx)))[:len(tx)]


@pytest.mark.parametrize("st", [0x00, 0xFF, 0x02, 0x83])
def test_no_chip_detected(st):
    with pytest.raises(H.NoChipError):
        H.TickHost(Fake(status=st)).nop()


def test_pull_decoding():
    assert H.decode_pairs(bytes([0x80, 5, 0, 0, 0x83, 7])) == [(0, 5), (3, 7)]
    with pytest.raises(H.LinkError):
        H.decode_pairs(bytes([0x84, 1]))
    with pytest.raises(H.LinkError):
        H.decode_pairs(bytes([0x00, 1]))


def test_reads_strip_header_bytes():
    h = H.TickHost(Fake([b"\x00\x00" + bytes([0x39])]))
    assert h.chip_id() == 0x39
    h = H.TickHost(Fake([b"\x00\x00" + bytes([0x12, 0x34, 0xAB, 0xCD])]))
    assert h.imem_read(0, 2) == [0x1234, 0xABCD]


def test_ranges_and_chunking():
    f = Fake()
    h = H.TickHost(f, chunk=64)
    h.imem_write(0, list(range(128)))
    assert [tx[:2] for tx in f.sent] == [bytes([3, a]) for a in (0, 32, 64, 96)]
    assert all(len(tx) == 2 + 64 for tx in f.sent)
    for bad in (lambda: h.imem_write(120, [0] * 9), lambda: h.dmem_read(60, 5),
                lambda: h.cfg_read(0xFF, 2), lambda: h.push(2, [1]), lambda: h.push(0, [256])):
        with pytest.raises(ValueError):
            bad()


def test_send_respects_tx_free_and_last_on_final_chunk():
    # TX_FREE answers: 3, 0 (poll again), 8
    f = Fake([b"\x00\x00\x03", b"", b"\x00\x00\x00", b"\x00\x00\x08", b""])
    h = H.TickHost(f)
    h.send(1, [1, 2, 3, 4, 5], last=True)
    pushes = [tx for tx in f.sent if tx[0] & 0xF0 == 0x10]
    assert pushes == [bytes([0x14, 1, 2, 3]), bytes([0x15, 4, 5])]


def _progs_reference(cases):
    code = (
        "import json, sys\n"
        f"sys.path[:0] = [{str(ROOT / 'verification/model2')!r}, {str(ROOT / 'sw')!r}, {str(ROOT)!r}]\n"
        "from progs import build\n"
        "out = []\n"
        "for t0, t1, params in json.loads(sys.argv[1]):\n"
        "    img, cfg = build(t0, t1, params)\n"
        "    out.append([img.words, list(cfg.to_bytes())])\n"
        "print(json.dumps(out))\n")
    r = subprocess.run([sys.executable, "-c", code, json.dumps(cases)], capture_output=True,
                       text=True, check=True)
    return json.loads(r.stdout)


def test_program2_matches_model_test_loader():
    names = sorted(p.stem for p in PROGRAMS_V2.glob("*.asm"))
    need = {"uart_tx": {"baud": 1e6}, "uart_rx": {"baud": 1e6}, "spi_monitor": {"cs_pad": 4, "sclk_pad": 5, "data_pad": 6}}
    cases = [[n, None, need.get(n, {})] for n in names]
    cases += [["uart_tx", "uart_rx", {"baud": 115200}],
              ["spi_controller", None, {"cpol": 1, "cpha": 1, "per": 5.0, "smp_dly": 2}],
              ["spi_target", None, {"cpol": 1, "cpha": 0}],
              [None, "i2c_target", {}],
              ["spi_monitor", "spi_monitor", {"cs_pad": 4, "sclk_pad": 5, "data_pad": 6}]]
    ref = _progs_reference(cases)
    for (t0, t1, params), (words, cfg) in zip(cases, ref):
        p = build(t0, t1, params)
        assert p.words == words, (t0, t1, params)
        assert list(p.cfg_bytes()) == cfg, (t0, t1, params)


MPY = shutil.which("micropython")
MPY_SCRIPT = r"""
import sys
sys.path[:0] = [%(tick)r, %(bridge)r, %(here)r]
import host2, tick_bridge, pinsim
# bridge: bit order and sampling, on MicroPython itself
dev = pinsim.EchoDevice()
spi = tick_bridge.BitBangSpi(pin_class=dev.pin_class())
br = tick_bridge.Bridge(spi)
assert br.handle("P") == "OK tick-bridge 1", br.handle("P")
assert br.handle("X 0012ab80") == "OK 010012ab", br.handle("X 0012ab80")
assert dev.rx == [0x00, 0x12, 0xAB, 0x80]
assert br.handle("X 0g").startswith("ER")
assert br.handle("C 1000").startswith("ER")
# host2 on MicroPython over that bridge-less SPI: NOP sees the live marker
h = host2.TickHost(spi)
assert h.nop() == 0x01
assert host2.enc_push(1, [1, 2], True, True) == bytes([0x17, 1, 2])
assert host2.decode_pairs(bytes([0x81, 9, 0, 0])) == [(1, 9)]
try:
    host2.TickHost(lambda tx: bytes(len(tx))).nop()
    raise SystemExit("no NoChipError")
except host2.NoChipError:
    pass
print("MPY-OK")
"""


@pytest.mark.skipif(MPY is None, reason="micropython (unix port) not installed")
def test_host2_and_bridge_run_on_micropython():
    script = MPY_SCRIPT % {"tick": str(ROOT / "sw/tick"), "bridge": str(ROOT / "sw/host/rp2350"),
                           "here": str(Path(__file__).parent)}
    r = subprocess.run([MPY, "-c", script], capture_output=True, text=True, timeout=60)
    assert "MPY-OK" in r.stdout, r.stdout + r.stderr
