"""PS/2, both sides, on the ISS (programs sw/programs/v2/ps2_*.asm)."""

import pytest

import ps2_cases as P
from tick.iss2 import Chip


@pytest.mark.parametrize("half_us", [30.0, 40.0, 50.0])  # 16.7, 12.5, 10 kHz
def test_host_receives(half_us):
    P.host_receives(Chip, half_us)


def test_host_reports_parity_stop_and_dead_device():
    P.host_errors(Chip)


@pytest.mark.parametrize("half_us", [30.0, 40.0, 50.0])
def test_host_sends_commands(half_us):
    P.host_sends(Chip, half_us)


def test_host_waits_15_ms_for_the_device():
    P.host_sends(Chip, cmds=(0xF4,), respond_us=14800.0)


def test_host_reports_missing_device():
    P.host_no_device(Chip)


def test_host_reports_missing_ack():
    P.host_no_ack(Chip)


def test_device_sends():
    P.device_sends(Chip)


def test_device_receives_commands():
    P.device_receives(Chip)


def test_device_reports_bad_parity():
    P.device_bad_parity(Chip)


@pytest.mark.parametrize("after", [1, 5, 9, 10])
def test_device_resends_after_inhibit(after):
    P.device_inhibited(Chip, after)


def test_device_command_cuts_scan_code():
    P.device_interrupted_by_command(Chip)


def test_board_clock_50_mhz():
    P.host_receives(Chip, 40.0, f=50e6, n=1, seed=3)
    P.device_sends(Chip, f=50e6, n=1)


def test_two_ports_share_one_program():
    P.two_ports(Chip)


def test_host_beside_jtag_controller():
    P.host_beside_jtag(Chip)


def test_chip_to_chip():
    P.chip_to_chip()
