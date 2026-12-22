"""Host-side helpers for the JTAG example programs (sw/programs/v2/jtag_*.asm)."""

from __future__ import annotations

# state -> (next if TMS = 0, next if TMS = 1); the order fixes the table index
TAP = {
    "TLR": ("RTI", "TLR"), "RTI": ("RTI", "SELDR"),
    "SHDR": ("SHDR", "EX1DR"), "CAPDR": ("SHDR", "EX1DR"),
    "SELDR": ("CAPDR", "SELIR"), "EX1DR": ("PAUDR", "UPDDR"),
    "PAUDR": ("PAUDR", "EX2DR"), "EX2DR": ("SHDR", "UPDDR"),
    "UPDDR": ("RTI", "SELDR"), "SELIR": ("CAPIR", "TLR"),
    "SHIR": ("SHIR", "EX1IR"), "CAPIR": ("SHIR", "EX1IR"),
    "EX1IR": ("PAUIR", "UPDIR"), "PAUIR": ("PAUIR", "EX2IR"),
    "EX2IR": ("SHIR", "UPDIR"), "UPDIR": ("RTI", "SELDR"),
}
_ACTION = {"TLR", "CAPDR", "UPDDR", "CAPIR", "UPDIR"}
_SHIFT = {"SHDR", "SHIR"}


def jtag_target_dmem(idcode: int) -> list[int]:
    """The 64 data-memory bytes jtag_target.asm needs."""
    assert idcode & 1, "IEEE 1149.1: IDCODE bit 0 is 1"
    names = list(TAP)

    def entry(s: str) -> int:
        return 2 * names.index(s) | (0xC0 if s in _SHIFT else 0x80 if s in _ACTION else 0)

    m = [entry(n) for s in names for n in TAP[s]] + [0] * 32
    m[36:40] = list(idcode.to_bytes(4, "little"))
    m[44:47] = [0x80, 0, 3]
    m[60:63] = [0x08, 0, 0]
    return m


# -- jtag_controller: host FIFO entries as (byte, last, cmd) ------------------------

def walk(tms: str) -> list[tuple[int, bool, bool]]:
    """TMS bits in clocking order, e.g. "111110"."""
    out = []
    for i in range(0, len(tms), 6):
        part = tms[i:i + 6]
        out.append((sum(int(b) << k for k, b in enumerate(part)) | 1 << len(part), False, True))
    return out


def shift(bits: list[int]) -> list[tuple[int, bool, bool]]:
    """Shift bits (first one first) from Shift-xR, ending in Exit1-xR."""
    n = (len(bits) - 1) % 8 + 1
    out = [] if n == 8 else [(0x80 | (n - 1), False, True)]
    chunks = [bits[i:i + 8] for i in range(0, len(bits), 8)]
    for i, c in enumerate(chunks):
        if i == len(chunks) - 1:
            out[len(out):] = [(sum(b << k for k, b in enumerate(c)), True, False)]
        else:
            out.append((sum(b << k for k, b in enumerate(c)), False, False))
    # the size command goes right before the LAST byte
    if n != 8 and len(chunks) > 1:
        out = out[1:-1] + [out[0], out[-1]]
    return out


def tdo_bits(replies: list[tuple[int, int]], n: int) -> list[int]:
    """TDO bits of one shift of n bits from the (tag, byte) replies."""
    k = (n - 1) % 8 + 1
    bits: list[int] = []
    for _tag, b in replies[:-1]:
        bits += [(b >> i) & 1 for i in range(8)]
    b = replies[-1][1] >> (8 - k)
    return bits + [(b >> i) & 1 for i in range(k)]
