"""Helpers for v2 ISS (iss2) model tests."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sw"))
sys.path.insert(0, str(ROOT))

from tick.cfg2 import Cfg2, dict_to_thread_cfg
from tick.isa import PinMode
from tick.iss2 import Chip, N_PINS


def make_cfg(
    t0: dict | None = None,
    t1: dict | None = None,
    start0: int = 0,
    start1: int = 0,
) -> Cfg2:
    cfg = Cfg2()
    d0 = {
        "pins": [
            {"physical": 0, "mode": PinMode.PUSHPULL, "idle": 1},
            {"physical": 1, "mode": PinMode.PUSHPULL, "idle": 1},
            {"physical": 2, "mode": PinMode.PUSHPULL, "idle": 1},
            {"physical": 3, "mode": PinMode.PUSHPULL, "idle": 1},
        ],
        "start_pc": start0,
        "per": 8.0,
    }
    d1 = {
        "pins": [
            {"physical": 4, "mode": PinMode.PUSHPULL, "idle": 1},
            {"physical": 5, "mode": PinMode.PUSHPULL, "idle": 1},
            {"physical": 6, "mode": PinMode.PUSHPULL, "idle": 1},
            {"physical": 7, "mode": PinMode.PUSHPULL, "idle": 1},
        ],
        "start_pc": start1,
        "per": 8.0,
    }
    if t0:
        d0.update(t0)
    if t1:
        d1.update(t1)
    cfg.threads[0] = dict_to_thread_cfg(d0)
    cfg.threads[1] = dict_to_thread_cfg(d1)
    return cfg


def boot(chip: Chip, enable=(True, True), settle: int = 3) -> None:
    """Enable + RUN; settle past the enable-registration cycle (CORE-12)."""
    chip.enable = list(enable)
    chip.run = True
    for _ in range(settle):
        chip.step([1] * N_PINS)


def ones() -> list[int]:
    return [1] * N_PINS


def visible_in_cycle(chip: Chip, t: int, lp: int) -> tuple[int, int]:
    """Value that logic executing in the next ``step()`` sees.

    Read *before* that step and label with that step's ``chip.cycle``.
    """
    return chip.cycle, chip.visible_lp(t, lp)
