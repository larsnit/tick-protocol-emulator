"""Gate 3 mutants of the host-link command layer (VER-03 style): each mutant
must make verification/rtl2/test_chip_spi.py fail (full-chip lockstep and the
SPI-level checks). Restores the source afterwards.

    python verification/rtl2/mutate_chip.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src" / "v2" / "tk2_hl_cmd.sv"

MUTANTS = [
    ("CFG_READ auto-increment address",
     "hop_cfg_re = 1'b1; hop_cfg_raddr = in_data ? addr_inc : addr;",
     "hop_cfg_re = 1'b1; hop_cfg_raddr = addr;"),
    ("PUSH to the wrong thread",
     "if (is_push && hold_valid) hop_push[cmd[2]] = 1'b1;",
     "if (is_push && hold_valid) hop_push[0] = 1'b1;"),
    ("no ABORTED at CS_n rise",
     "hop_linkerr_set[3] = unit_open;", "hop_linkerr_set[3] = 1'b0;"),
    ("TAGBYTE without the tag",
     "tx_byte    <= t2h_empty[pull_t] ? 8'h00 : {1'b1, 5'b00000, head[9:8]};",
     "tx_byte    <= t2h_empty[pull_t] ? 8'h00 : {1'b1, 5'b00000, 2'b00};"),
    ("no BADCMD",
     "if (in_cmd && !(rx_byte inside", "if (1'b0 && !(rx_byte inside"),
    ("IMEM_READ sends LO first",
     "if (cmd == C_IMEM_R) tx_byte <= word_q[15:8];",
     "if (cmd == C_IMEM_R) tx_byte <= word_q[7:0];"),
    ("PUSH to T1 decoded as bad command",
     "else if (rx_byte[7:3] == 5'b00010)              state <= S_DATA;",
     "else if (rx_byte[7:2] == 6'b000100)             state <= S_DATA;"),
    ("IMEM_READ data while busy not zeroed",
     "if (word_ld) word_q <= busy ? 16'h0000 : imem_rdata;",
     "if (word_ld) word_q <= imem_rdata;"),
    ("LAST never set",
     "hop_push_last    = cmd[0];", "hop_push_last    = 1'b0;"),
]


def main() -> int:
    orig = SRC.read_text()
    survived = []
    try:
        for name, a, b in MUTANTS:
            assert orig.count(a) == 1, f"mutant site not unique: {name}"
            SRC.write_text(orig.replace(a, b))
            r = subprocess.run([sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider",
                                str(REPO / "verification" / "rtl2" / "test_chip_spi.py")],
                               cwd=REPO, capture_output=True, text=True)
            killed = r.returncode != 0
            print(f"{'KILLED  ' if killed else 'SURVIVED'} {name}", flush=True)
            if not killed:
                survived.append(name)
    finally:
        SRC.write_text(orig)
    print(f"{len(MUTANTS) - len(survived)}/{len(MUTANTS)} killed")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
