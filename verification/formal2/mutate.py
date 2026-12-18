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

import re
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


L, P, C = ["tk2_lane.sby"], ["tk2_pins.sby"], ["tk2_core.sby"]
MUTANTS: list[Mutant] = [
    Mutant("stranded post", "tk2_lane.sv",
           "      n.inp = e;\n    end\n    x_fresh", "    end\n    x_fresh", L),
    Mutant("timer restart by a tick-WAIT", "tk2_lane.sv",
           "n.active.wait_tc);             // EXCEPTION Q-09",
           "n.active.wait_tc); cmd_start = 1'b1;  // MUTANT", L),
    Mutant("missing cancel", "tk2_lane.sv",
           "    end else if (q.cancel_arm) begin\n      clear_queue();",
           "    end else if (q.cancel_arm) begin\n      t_stop = 1'b1;", L),
    Mutant("accept beats cancel", "tk2_lane.sv",
           "    end else if (q.cancel_arm) begin\n      clear_queue();",
           "    end else if (q.cancel_arm && !req.valid) begin\n      clear_queue();", L),
    Mutant("dry detected one tick late", "tk2_lane.sv",
           "if (x_done_trailing && !n.active.v && c_clk_en && !c_cpha &&",
           "if (1'b0 && x_done_trailing && !n.active.v && c_clk_en && !c_cpha &&", L),
    Mutant("cross-lane pin drive", "tk2_pins.sv",
           "drv_bit[4+lp]  = lp_drive_t1[lp];", "drv_bit[4+lp]  = lp_drive_t0[lp];", P),
    Mutant("WAIT.Q sees a stale latched edge", "tk2_lane.sv",
           "(n.active.wait_mask[3:0] & ev_live) != 4'd0) begin   // Q-13",
           "(n.active.wait_mask[3:0] & ev_now) != 4'd0) begin   // MUTANT", L),
    Mutant("stretch begins on a CPHA = 1 trailing tick", "tk2_lane.sv",
           "(!c_pin_src || x_tick_lead))) begin  // dry tick",
           "(!c_pin_src || !x_tick_lead))) begin  // MUTANT", L),
    Mutant("stretch ends only on a tick", "tk2_lane.sv",
           "if (x_activated || !(cmd_stop", "if ((x_activated && tick) || !(cmd_stop", L),
    Mutant("in-job leaves open-drain DOUT driven low", "tk2_lane.sv",
           "out_bit = (j.mode == 2'd1) | ", "out_bit = 1'b0 | ", L),
]
# Gate 2: core mutants against the unbounded core proof (tk2_core.sby prove).
MUTANTS += [
    Mutant("core: timed SET issued with no credit", "tk2_core.sv",
           "if (imem_rdata[11] && ln.credit == 2'd0) stall = 1'b1;  // CORE-05/06",
           "if (1'b0) stall = 1'b1;  // MUTANT", C),
    Mutant("core: trap does not squash the X of thread 0", "tk2_core.sv",
           "        if (!slot) squash = 1'b1;\n", "", C),
    Mutant("core: fetch uses the slot thread's own next PC", "tk2_core.sv",
           "assign imem_raddr = q_par ? n0.pc : n1.pc;", "assign imem_raddr = q_par ? n1.pc : n0.pc;", C),
    Mutant("core: a disabled thread executes", "tk2_core.sv",
           "if (!squash && q_en[slot]) begin", "if (!squash) begin", C),
    Mutant("core: lane wake missed in the slot", "tk2_core.sv",
           "WR_LANE: if (ln.wake) begin", "WR_LANE: if (ln.wake && ln.tick) begin", C),
    Mutant("core: LDM/STM base register from the wrong field", "tk2_core.sv",
           "qs_regs[imem_rdata[8:7]]", "qs_regs[imem_rdata[10:9]]", C),
    Mutant("core: enable edge does not load START_PC", "tk2_core.sv",
           "    r.pc = pc0;\n", "    r.pc = 7'd0;\n", C),
    Mutant("core: PULL on an empty FIFO pops", "tk2_core.sv",
           "              if (h_empty) begin\n", "              if (h_empty && 1'b0) begin\n", C),
    Mutant("core: SIG goes to the sender", "tk2_core.sv",
           "n_sig[~slot] = 1'b1;", "n_sig[slot] = 1'b1;", C),
    Mutant("core: tick-WAIT with rearm reaches the lane", "tk2_core.sv",
           "(imem_rdata[4] || imem_rdata[10])", "imem_rdata[4]", C),
]
# Mutant runs use a shorter lane depth; a killed mutant fails within it.
MUTANT_DEPTH = {"tk2_lane.sby": 12}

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


def run_job(sby: str, src: Path, task: str = "") -> bool:
    """True if the job passes."""
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        text = (HERE / sby).read_text().replace("../../src/v2/", f"{src}/")
        text = text.replace("props/", f"{HERE}/props/")
        if sby in MUTANT_DEPTH:
            text = re.sub(r"(bmc: depth) \d+", rf"\1 {MUTANT_DEPTH[sby]}", text)
        (work / sby).write_text(text)
        task = task or ("prove" if sby in ("tk2_pins.sby", "tk2_core.sby") else "bmc")
        r = subprocess.run(["sby", "-f", sby, task], cwd=work, capture_output=True, text=True)
        if r.returncode != 0 and "DONE (FAIL" not in r.stdout:
            raise SystemExit(f"{sby}: not a proof failure (tool error?)\n{r.stdout[-2000:]}")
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
