"""Self-tests of the gate-1 shadow harness (G1-0, VER-04).

These prove the harness can fail: a wrong RTL output is caught at the right
cycle, every output field is compared, and cycle 0 is observed through the
RTL's debug counter rather than assumed.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tick.assembler import link_threads
from tick.cfg2 import Cfg2, dict_to_thread_cfg
from tick.isa import PinMode
from tick import iss2

from rtl2.shadow import layout, shadow

REPO = Path(__file__).resolve().parents[2]

PROG = """
loop: SET lp0=1
      SET lp0=0
      JMP AL, loop
"""
HANG = "hang: JMP AL, hang\n"


def _cfg() -> Cfg2:
    cfg = Cfg2()
    pins = [{"physical": i, "mode": PinMode.PUSHPULL, "idle": 1} for i in range(4)]
    cfg.threads[0] = dict_to_thread_cfg({"pins": pins, "per": 8.0})
    cfg.threads[1] = dict_to_thread_cfg(
        {"pins": [{"physical": 4 + i, "mode": PinMode.INPUT, "idle": 1} for i in range(4)]}
    )
    return cfg


def _run(chip, n: int) -> None:
    chip.enable = [True, False]
    chip.run = True
    for _ in range(n):
        chip.step([1] * 8)


@pytest.fixture
def hooked():
    shadow.install()
    yield
    shadow.finish_all()
    shadow.uninstall()


def test_VER04_layout_matches_tk2_pkg():
    """REQ_FIELDS (LSB first) equals lane_req_t (packed MSB first) in tk2_pkg.sv."""
    src = (REPO / "src/v2/tk2_pkg.sv").read_text()
    body = re.search(r"typedef struct packed \{(.*?)\} lane_req_t;", src, re.S).group(1)
    fields = []
    for line in body.splitlines():
        m = re.match(r"\s*(logic(?:\s*\[(\d+):0\])?|req_kind_e)\s+(\w+);", line)
        if m:
            w = 3 if m.group(1) == "req_kind_e" else (int(m.group(2)) + 1 if m.group(2) else 1)
            fields.append((m.group(3), w))
    assert list(reversed(fields)) == layout.REQ_FIELDS


def test_VER04_stub_fails_at_first_divergence(hooked):
    """The G1-0 stub (outputs at reset values) mismatches exactly where the ISS
    first leaves those values; never earlier, never later."""
    shadow.uninstall()
    ref = iss2.Chip(link_threads([PROG, HANG]), _cfg())
    stub = {n: 0 for n, _ in layout.OUT_FLAT}
    stub.update({f"credit_t{t}": 3 for t in range(2)})
    stub.update({f"cfg_ok_t{t}": 1 for t in range(2)})
    stub.update({"vis_raw": 0xFF, "vis_filt": 0xFF})
    expected = None
    ref.enable = [True, False]
    ref.run = True
    for c in range(60):
        want = shadow.iss_outputs(ref)
        got = dict(stub, dbg_cycle=c)
        if shadow.compare_fields(want, got):
            expected = c
            break
        ref.step([1] * 8)
    assert expected is not None and expected > 0

    shadow.install()
    chip = iss2.Chip(link_threads([PROG, HANG]), _cfg())
    _run(chip, 60)
    mm = chip._shadow.mismatch
    if mm is None:
        pytest.skip("RTL beyond the G1-0 stub: covered by the corruption self-test")
    assert mm.cycle == expected, str(mm)


@pytest.mark.parametrize("field_name,at", [("pad_oe", 0), ("credit_t1", 7), ("dbg_cycle", 0), ("time_t0", 13)])
def test_VER04_corrupted_output_caught_at_its_cycle(hooked, field_name, at):
    chip = iss2.Chip(link_threads([HANG, HANG]), Cfg2())
    chip._shadow.rtl.corrupt(field_name, at)
    for _ in range(40):
        chip.step([1] * 8)
    mm = chip._shadow.mismatch
    if field_name == "pad_oe":
        # pad_out is compared only where OE is on; OE itself always.
        assert mm is not None and mm.cycle == at
    else:
        assert mm is not None and mm.cycle == at and mm.diffs[0][0] == field_name


def test_VER04_every_output_field_compared(hooked):
    chip = iss2.Chip(link_threads([HANG, HANG]), Cfg2())
    chip.step([1] * 8)
    assert chip._shadow.checked_fields == {n for n, _ in layout.OUT_FLAT}


def test_VER04_cycle0_observed(hooked):
    """The first comparison is of cycle 0, through dbg_cycle (not assumed)."""
    chip = iss2.Chip(link_threads([HANG, HANG]), Cfg2())
    chip._shadow.rtl.corrupt("dbg_cycle", 0)
    chip.step([1] * 8)
    assert chip._shadow.mismatch is not None and chip._shadow.mismatch.cycle == 0
