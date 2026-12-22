"""JTAG, both sides, on the ISS (programs sw/programs/v2/jtag_*.asm)."""

import os

import pytest

import jtag_cases as J
from tick.iss2 import Chip


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("per,smp_dly", [(5.0, 0), (2.0, 3), (2.0, 4), (50.0, 0)])
def test_controller(per, smp_dly, seed):
    J.controller_single(Chip, per, smp_dly, seed)


def test_controller_chain_of_two():
    J.controller_chain(Chip)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_target(seed):
    J.target(Chip, 50.0, seed)


@pytest.mark.parametrize("seed", range(1, 9))
def test_target_at_f64(seed):
    J.target(Chip, 32.0, seed, t=seed % 2)   # 781 kHz at 50 MHz, the limit


def test_controller_runs_gapless_at_f4():
    assert set(J.controller_tck_pattern(Chip, 2.0, 3)) == {4}


@pytest.mark.skipif("OPENCORES_TAP" not in os.environ,
                    reason="set OPENCORES_TAP to freecores/jtag tap/rtl/verilog")
@pytest.mark.parametrize("per,smp_dly", [(5.0, 0), (2.0, 3)])
def test_controller_against_opencores_tap(tmp_path, per, smp_dly):
    from verification.bus.jtag import build_opencores_tap
    J.controller_opencores(Chip, build_opencores_tap(os.environ["OPENCORES_TAP"], tmp_path),
                           per, smp_dly)
