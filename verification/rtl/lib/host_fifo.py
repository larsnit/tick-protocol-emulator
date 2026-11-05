"""HostLink FIFO read helpers."""

from __future__ import annotations

from tick.host_link import HostLink


async def pop_host_word(host: HostLink) -> int | None:
    """Pop one core→host word as 10-bit (data | tag<<8), or None if empty."""
    got = await host.pull()
    if got is None:
        return None
    tag, data = got
    return (data & 0xFF) | ((tag & 3) << 8)


async def pop_host_data(host: HostLink) -> int | None:
    """Pop data byte only; None if empty."""
    got = await host.pull()
    if got is None:
        return None
    _tag, data = got
    return data & 0xFF
