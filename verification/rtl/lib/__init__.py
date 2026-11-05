"""Shared helpers for cocotb RTL / gate-level tests."""

from .rtl_only import RTL_ONLY
from .lockstep_harness import (
    UO_RUN_LEAD_CYCLES,
    SPI_EXEC_WARMUP,
    SPI_PIN_LEAD,
    await_run_rise,
    start_run,
    drive_ext,
    rtl_pads,
    rtl_run_pad_trace,
    lockstep_pins,
)
from .pads import pin_pair, pin0_trace, iss_pad_trace
from .host_fifo import pop_host_word, pop_host_data
from .lockstep import lockstep_ext

__all__ = [
    "RTL_ONLY",
    "UO_RUN_LEAD_CYCLES",
    "SPI_EXEC_WARMUP",
    "SPI_PIN_LEAD",
    "await_run_rise",
    "start_run",
    "drive_ext",
    "rtl_pads",
    "rtl_run_pad_trace",
    "lockstep_pins",
    "pin_pair",
    "pin0_trace",
    "iss_pad_trace",
    "pop_host_word",
    "pop_host_data",
    "lockstep_ext",
]
