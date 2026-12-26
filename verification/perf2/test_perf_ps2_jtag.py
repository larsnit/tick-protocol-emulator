"""PS/2 and JTAG at the pads of the full RTL chip (same cases and bus models as
verification/model2/test_proto_ps2.py and test_proto_jtag.py), every host byte
over the SPI link, the ISS in lockstep."""

import os

import pytest

import jtag_cases as J
import ps2_cases as P
from padchip import PadChip


@pytest.mark.parametrize("case", [
    lambda: P.host_receives(PadChip, 30.0),
    lambda: P.host_receives(PadChip, 50.0),
    lambda: P.host_errors(PadChip),
    lambda: P.host_sends(PadChip, 30.0),
    lambda: P.host_sends(PadChip, 50.0),
    lambda: P.host_no_ack(PadChip),
    lambda: P.device_sends(PadChip),
    lambda: P.device_receives(PadChip),
    lambda: P.device_bad_parity(PadChip),
    lambda: P.device_inhibited(PadChip, 5),
    lambda: P.device_inhibited(PadChip, 10),
    lambda: P.device_interrupted_by_command(PadChip),
], ids=["host-rx-16.7k", "host-rx-10k", "host-errors", "host-tx-16.7k", "host-tx-10k", "host-no-ack",
        "dev-tx", "dev-rx", "dev-parity", "dev-inhibit-5", "dev-inhibit-10", "dev-cut"])
def test_ps2(case):
    case()


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("per,smp_dly", [(5.0, 0), (2.0, 3), (2.0, 4)])
def test_jtag_controller(per, smp_dly, seed):
    J.controller_single(PadChip, per, smp_dly, seed)


def test_jtag_controller_chain_of_two():
    J.controller_chain(PadChip)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_jtag_target(seed):
    J.target(PadChip, 50.0, seed)


def test_jtag_target_at_f64_on_thread_1():
    J.target(PadChip, 32.0, 4, t=1)


def test_ps2_two_ports_share_one_program():
    P.two_ports(PadChip)


def test_ps2_host_beside_jtag_controller():
    P.host_beside_jtag(PadChip)


@pytest.mark.skipif("OPENCORES_TAP" not in os.environ,
                    reason="set OPENCORES_TAP to freecores/jtag tap/rtl/verilog")
@pytest.mark.parametrize("per,smp_dly", [(5.0, 0), (2.0, 3)])
def test_jtag_controller_against_opencores_tap(tmp_path, per, smp_dly):
    from verification.bus.jtag import build_opencores_tap
    J.controller_opencores(PadChip, build_opencores_tap(os.environ["OPENCORES_TAP"], tmp_path),
                           per, smp_dly)
