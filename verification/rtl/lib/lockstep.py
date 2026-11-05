"""ISS↔RTL registered-pad lockstep via HostLink."""

from __future__ import annotations

from typing import Sequence

from cocotb.triggers import RisingEdge

from tick import Machine
from tick.cfg import dict_to_bytes
from tick.host_link import HostLink

from .lockstep_harness import UO_RUN_LEAD_CYCLES, rtl_pads, start_run
from .pads import pin_pair


async def lockstep_ext(
    dut,
    img: list[int],
    cfg: dict,
    ext: Sequence[int],
    host: Sequence[int] = (),
    *,
    check: bool = True,
    align: int | None = None,
):
    """Offline ISS vs RTL registered pads after HostLink load/RUN.

    ``align`` (default ``UO_RUN_LEAD_CYCLES``) shifts pad compare.
    Timer-driven controller tests often need ``align=0``.
    """
    if align is None:
        align = UO_RUN_LEAD_CYCLES
    m = Machine()
    m.load(img, [cfg])
    for hw in host:
        m.host_push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    iss = []
    for cy in range(len(ext)):
        m.phys_ext = [(ext[cy] >> p) & 1 for p in range(8)]
        m.step()
        iss.append(pin_pair(m))

    hl = HostLink(dut)
    await hl.reset()
    await hl.cfg_write_map(dict_to_bytes(0, cfg, enable_mask=None))
    await hl.cfg_write_map({0x00: 0x01})
    await hl.load_program(img)
    for hw in host:
        await hl.push(hw & 0xFF, last=bool(hw & 0x100), cmd=bool(hw & 0x200))
    dut.uio_in.value = ext[0] if ext else 0
    await start_run(hl, dut)
    rtl = []
    for cy in range(len(ext) + align):
        dut.uio_in.value = ext[min(cy, len(ext) - 1)]
        await RisingEdge(dut.clk)
        rtl.append(rtl_pads(dut))
    if check:
        for i, (io, ie) in enumerate(iss):
            ro, re = rtl[i + align]
            assert ie == re and (io & ie) == (ro & re), (
                f"cy={i} ISS=({io:#04x},{ie:#04x}) RTL=({ro:#04x},{re:#04x})"
            )
    return iss, rtl
