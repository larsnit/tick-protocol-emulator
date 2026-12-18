"""Copy of the IHP standard-cell models for Icarus Verilog 12.

The flip-flop and latch models take their inputs through `delayed_*` signals
that only the $setuphold / $recrem timing checks drive. Icarus 12 does not
support those ("delayed signal ... will not be driven"), so every sequential
cell would stay X. This adds `assign delayed_X = X;` for each such signal
(zero-delay functional simulation, which is what the GL test is). Usage:
python cells_for_icarus.py <cells.v> <out.v>
"""
import re
import sys

src = open(sys.argv[1]).read()


def patch(m: re.Match) -> str:
    names = re.findall(r"delayed_(\w+)", m.group(0))
    return m.group(0) + "".join(f"\n\tassign delayed_{n} = {n};" for n in names)


out = re.sub(r"wire\s+delayed_\w+(?:\s*,\s*delayed_\w+)*\s*;", patch, src)
open(sys.argv[2], "w").write(out)
