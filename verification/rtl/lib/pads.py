"""Pad / pin-trace helpers shared by protocol and lockstep tests."""

from __future__ import annotations

from tick import Machine


def pin_pair(m: Machine) -> tuple[int, int]:
    """Registered-style (out, oe) from ISS phys_*."""
    out = oe = 0
    for p in range(8):
        if m.phys_oe[p]:
            oe |= 1 << p
            out |= (m.phys_drive[p] & 1) << p
    return out, oe


def pin0_trace(pads: list[tuple[int, int]], *, idle: int = 1) -> list[int]:
    """Per-cycle pin0 level; ``idle`` when OE is off."""
    return [(out & 1) if (oe & 1) else idle for out, oe in pads]


def iss_pad_trace(
    m: Machine, n: int, ext: list[int] | None = None
) -> list[tuple[int, int]]:
    """Step ISS ``n`` cycles; return (out, oe) per cycle."""
    tr: list[tuple[int, int]] = []
    for cy in range(n):
        if ext is not None:
            byte = ext[min(cy, len(ext) - 1)]
            m.phys_ext = [(byte >> p) & 1 for p in range(8)]
        m.step()
        tr.append(pin_pair(m))
    return tr
