"""VER-03 mutation runner: each mutant must make at least one proof fail.

    python verification/formal2/mutate.py [NAME ...]

A mutant is a textual edit of one RTL file (MUTANTS below). For each, the
runner copies src/v2 to a scratch directory, applies the edit (it must match
exactly once), runs the named SBY job(s) against the copy, and reports
"killed" if any job fails. A mutant whose edit no longer matches is an
error, never a pass. The list grows with the milestones; the 10 VER-03
mutants must all be present and killed before gate 1 closes.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


@dataclass
class Mutant:
    name: str          # VER-03 wording
    file: str          # under src/v2
    find: str
    replace: str
    jobs: list[str]    # SBY files (task "bmc" or "prove") expected to fail


# Filled in per milestone (G1-2: first four VER-03 mutants, and so on).
MUTANTS: list[Mutant] = []

VER03 = [
    "stranded post",
    "timer restart by a tick-WAIT",
    "missing cancel",
    "accept beats cancel",
    "dry detected one tick late",
    "cross-lane pin drive",
    "WAIT.Q sees a stale latched edge",
    "stretch begins on a CPHA = 1 trailing tick",
    "stretch ends only on a tick",
    "in-job leaves open-drain DOUT driven low",
]


def run_job(sby: str, src: Path, task: str = "bmc") -> bool:
    """True if the job passes."""
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        text = (HERE / sby).read_text().replace("../../src/v2/", f"{src}/")
        text = text.replace("props/", f"{HERE}/props/")
        (work / sby).write_text(text)
        r = subprocess.run(["sby", "-f", sby, task], cwd=work, capture_output=True, text=True)
        return r.returncode == 0


def main(names: list[str]) -> int:
    todo = [m for m in MUTANTS if not names or m.name in names]
    missing = [v for v in VER03 if v not in {m.name for m in MUTANTS}]
    bad = 0
    for m in todo:
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "v2"
            shutil.copytree(REPO / "src" / "v2", src)
            f = src / m.file
            text = f.read_text()
            if text.count(m.find) != 1:
                print(f"ERROR  {m.name}: edit matches {text.count(m.find)} times in {m.file}")
                bad += 1
                continue
            f.write_text(text.replace(m.find, m.replace))
            killed = any(not run_job(j, src) for j in m.jobs)
            print(f"{'killed' if killed else 'SURVIVED'}  {m.name}")
            bad += 0 if killed else 1
    if missing:
        print(f"not yet defined ({len(missing)}/10): " + "; ".join(missing))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
