#!/usr/bin/env python3
"""Generate ISA v1.0 tables in docs/isa.md from sw/tick/isa.py (ISS-04)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sw"))

from tick.cfg2 import cfg_map_markdown  # noqa: E402
from tick.isa import (  # noqa: E402
    AluFn,
    ErrBit,
    EventKind,
    JmpCond,
    Op,
    Spr,
    WaitTc,
)

BEGIN = "<!-- BEGIN ISA_V1_TABLES -->"
END = "<!-- END ISA_V1_TABLES -->"
BEGIN_CFG = "<!-- BEGIN CFG_V2_MAP -->"
END_CFG = "<!-- END CFG_V2_MAP -->"


def _op_rows() -> list[str]:
    rows = [
        "| Op | Code | Notes |",
        "|---|---|---|",
    ]
    notes = {
        Op.SET: "`SET[.T][.E]`",
        Op.IN: "`IN[.T]`",
        Op.WAIT: "`WAIT` / `WAIT.Q` (Q bit)",
        Op.JMP: "7-bit address",
        Op.LDI: "",
        Op.ALU: "MOV ADD SUB AND OR XOR CMP SHR",
        Op.XFER: "n−1 stored",
        Op.PULL: "`PULL[.NB]`",
        Op.PUSH: "",
        Op.MFS: "",
        Op.MTS: "",
        Op.LDM: "`LDM` / `STM` (store bit)",
        Op.ALUI: "ADDI ANDI XORI CMPI",
    }
    for op in Op:
        rows.append(f"| {op.name} | `0b{op.value:04b}` | {notes.get(op, '')} |")
    rows.append("| *(reserved)* | `0b1101`–`0b1111` | NOP + sticky `ERR.ILL` (CORE-13) |")
    return rows


def _jmp_rows() -> list[str]:
    rows = [
        "| Code | Name | Meaning |",
        "|---|---|---|",
    ]
    meaning = {
        JmpCond.AL: "Always",
        JmpCond.Z: "Zero",
        JmpCond.NZ: "Not zero",
        JmpCond.C: "Carry / last bit set",
        JmpCond.NC: "Carry / last bit clear",
        JmpCond.R1DEC: "`r1--`; jump if was non-zero",
        JmpCond.E0: "Event 0 from last WAIT",
        JmpCond.E1: "Event 1 from last WAIT",
        JmpCond.E2: "Event 2 from last WAIT",
        JmpCond.E3: "Event 3 from last WAIT",
        JmpCond.TK: "Tick ended the last WAIT",
        JmpCond.LAST: "Last PULL carried LAST",
        JmpCond.CMD: "Last PULL was a command byte",
        JmpCond.HE: "Host FIFO empty",
        JmpCond.ERR: "Any sticky error",
        JmpCond.ARB: "Sticky `ERR.ARB`",
    }
    for cond in JmpCond:
        name = "r1--" if cond == JmpCond.R1DEC else cond.name
        rows.append(f"| {cond.value} | {name} | {meaning.get(cond, '')} |")
    return rows


def _spr_rows() -> list[str]:
    rows = [
        "| Code | Name | Access | Meaning |",
        "|---|---|---|---|",
    ]
    access = {
        Spr.RX: "R",
        Spr.RXH: "R",
        Spr.TIME_L: "R",
        Spr.TIME_H: "R",
        Spr.EVF: "R",
        Spr.ERR: "R/W",
        Spr.PER_L: "W",
        Spr.PER_M: "W",
        Spr.PER_H: "W",
        Spr.PHASE_L: "W",
        Spr.PHASE_H: "W",
        Spr.ECFG: "R/W",
        Spr.PC: "R/W",
        Spr.ID: "R",
        Spr.EVCLR: "R/W",
        Spr.SIG: "R/W",
    }
    meaning = {
        Spr.RX: "Engine result low byte",
        Spr.RXH: "Engine result high bits",
        Spr.TIME_L: "TIME low (latches TIME_H)",
        Spr.TIME_H: "TIME high latched",
        Spr.EVF: "Events from last WAIT",
        Spr.ERR: "Sticky errors (W1C); bit 6 = ILL",
        Spr.PER_L: "Period low",
        Spr.PER_M: "Period mid",
        Spr.PER_H: "Period high",
        Spr.PHASE_L: "Phase low",
        Spr.PHASE_H: "Phase high",
        Spr.ECFG: "Engine config alias",
        Spr.PC: "PC; write = computed jump",
        Spr.ID: "Version / IMEM / thread count",
        Spr.EVCLR: "Latched-edge pending / clear",
        Spr.SIG: "Write: SIG pending on other thread; read: 0",
    }
    for spr in Spr:
        rows.append(
            f"| {spr.value} | {spr.name} | {access.get(spr, '')} | {meaning.get(spr, '')} |"
        )
    return rows


def _encoding_rows() -> list[str]:
    return [
        "| Syntax | Encoding |",
        "|---|---|",
        "| `SET[.T][.E] mask, val` | `0000 T E mmmm vvvv --` |",
        "| `IN[.T] lp` | `0001 T - ll ----------` |",
        "| `WAIT evmask[, tc]` | `0010 tt eeeee 0 -----` |",
        "| `WAIT.Q evmask[, tc]` | `0010 tt eeeee 1 -----` |",
        "| `JMP cond, addr` | `0011 cccc aaaaaaa -` |",
        "| `LDI rd, imm8` | `0100 dd -- iiiiiiii` |",
        "| `ALU fn rd, rs` | `0101 fff dd ss -----` |",
        "| `XFER [rs,] n, mode` | `0110 ss nnnn mm ----` |",
        "| `PULL[.NB] rd` | `0111 dd b ---------` |",
        "| `PUSH rs, tag` | `1000 ss gg --------` |",
        "| `MFS rd, spr` | `1001 dd rrrr ------` |",
        "| `MTS spr, rs` | `1010 ss rrrr ------` |",
        "| `LDM rd, [rb+off]` | `1011 0 dd bb oooooo -` |",
        "| `STM rs, [rb+off]` | `1011 1 ss bb oooooo -` |",
        "| `ADDI/ANDI/XORI/CMPI rd, imm8` | `1100 ff dd iiiiiiii` |",
        "| reserved | `1101`–`1111` |",
    ]


def _err_event_rows() -> list[str]:
    err = [
        "| Bit | Name |",
        "|---|---|",
    ]
    for b in ErrBit:
        err.append(f"| {b.value} | {b.name} |")
    kinds = [
        "",
        "| Kind | Name |",
        "|---|---|",
    ]
    for k in EventKind:
        kinds.append(f"| {k.value} | {k.name} |")
    alui = [
        "",
        "| `ff` | Mnemonic |",
        "|---|---|",
        "| `00` | ADDI |",
        "| `01` | ANDI |",
        "| `10` | XORI |",
        "| `11` | CMPI |",
    ]
    tc = [
        "",
        "| `tc` | Name |",
        "|---|---|",
    ]
    for t in WaitTc:
        name = "(none)" if t == WaitTc.NONE else t.name.lower()
        tc.append(f"| `{t.value:02b}` | {name} |")
    alu = [
        "",
        "| Code | ALU fn |",
        "|---|---|",
    ]
    for fn in AluFn:
        alu.append(f"| {fn.value} | {fn.name} |")
    return err + kinds + alui + tc + alu


def generated_tables_markdown() -> str:
    parts = [
        "### Opcodes",
        "",
        *_op_rows(),
        "",
        "### Jump conditions",
        "",
        *_jmp_rows(),
        "",
        "### Special registers (SPR)",
        "",
        *_spr_rows(),
        "",
        "### Encoding",
        "",
        *_encoding_rows(),
        "",
        "### ERR bits, event kinds, ALUI, WAIT `tc`, ALU fn",
        "",
        *_err_event_rows(),
    ]
    return "\n".join(parts).rstrip() + "\n"


def tables_in_doc(doc: str) -> str:
    if BEGIN not in doc or END not in doc:
        raise ValueError(f"docs/isa.md missing {BEGIN} … {END} markers")
    start = doc.index(BEGIN) + len(BEGIN)
    end = doc.index(END)
    return doc[start:end].lstrip("\n")


def cfg_tables_in_doc(doc: str) -> str:
    if BEGIN_CFG not in doc or END_CFG not in doc:
        raise ValueError(f"docs/isa.md missing {BEGIN_CFG} … {END_CFG} markers")
    start = doc.index(BEGIN_CFG) + len(BEGIN_CFG)
    end = doc.index(END_CFG)
    return doc[start:end].lstrip("\n")


def generated_cfg_markdown() -> str:
    return cfg_map_markdown()


def render_v1_section() -> str:
    body = generated_tables_markdown()
    return (
        "## ISA v1.0 (Tick v2)\n"
        "\n"
        "Generated from `sw/tick/isa.py` by `scripts/gen_isa_tables.py`. Do not edit the\n"
        "tables by hand — change `isa.py` and re-run the script (ISS-04).\n"
        "\n"
        f"{BEGIN}\n"
        f"{body}"
        f"{END}\n"
    )


def patch_doc(doc: str) -> str:
    section = render_v1_section()
    if BEGIN in doc and END in doc:
        pre = doc[: doc.index(BEGIN)]
        # Walk back to the v1.0 heading if present
        marker = "## ISA v1.0"
        if marker in pre:
            pre = pre[: pre.rindex(marker)]
        post = doc[doc.index(END) + len(END) :]
        if post.startswith("\n"):
            post = post[1:]
        return pre + section + "\n" + post.lstrip("\n")
    # Insert after the opening status blurb (first horizontal rule).
    if "\n---\n" in doc:
        head, rest = doc.split("\n---\n", 1)
        return head + "\n---\n\n" + section + "\n---\n" + rest
    return section + "\n" + doc


def patch_cfg_section(doc: str) -> str:
    """Insert/replace the v2 config map under §2.1."""
    body = generated_cfg_markdown()
    block = (
        "#### v2 map (CFG-07)\n"
        "\n"
        "Generated from `sw/tick/cfg2.py` by `scripts/gen_isa_tables.py`.\n"
        "\n"
        f"{BEGIN_CFG}\n"
        f"{body}"
        f"{END_CFG}\n"
    )
    if BEGIN_CFG in doc and END_CFG in doc:
        pre = doc[: doc.index(BEGIN_CFG)]
        marker = "#### v2 map (CFG-07)"
        if marker in pre:
            pre = pre[: pre.rindex(marker)]
        post = doc[doc.index(END_CFG) + len(END_CFG) :]
        if post.startswith("\n"):
            post = post[1:]
        return pre + block + "\n" + post.lstrip("\n")
    anchor = "### 2.1 Configuration registers\n"
    if anchor not in doc:
        raise ValueError("docs/isa.md missing ### 2.1 Configuration registers")
    # Place v2 map immediately after the §2.1 heading.
    i = doc.index(anchor) + len(anchor)
    return doc[:i] + "\n" + block + "\n" + doc[i:].lstrip("\n")


def mark_v02_superseded(doc: str) -> str:
    needle = '# Protocol Emulator ASIC — ISA v0.2 ("Tick")'
    if needle in doc and "Superseded by v1.0" not in doc.split("\n", 5)[0]:
        doc = doc.replace(
            needle,
            '# Protocol Emulator ASIC — ISA v0.2 ("Tick")\n\n'
            "> **Superseded by v1.0** — see [ISA v1.0 (Tick v2)](#isa-v10-tick-v2) below for "
            "opcodes, encodings, SPRs and jump conditions. The remaining sections are kept as "
            "the v0.2 narrative reference.",
            1,
        )
    # Also mark key v0.2 instruction / encoding subsections.
    for h in (
        "## 3. Instruction set (11 of 16 opcodes)",
        "### 3.1 Jump conditions (4 bits)",
        "### 3.2 Special registers (4 bits)",
        "### 3.3 Encoding",
    ):
        if h in doc and "superseded by v1.0" not in doc[doc.index(h) : doc.index(h) + len(h) + 80].lower():
            doc = doc.replace(h, h + "\n\n*(Superseded by v1.0.)*", 1)
    return doc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--check",
        action="store_true",
        help="exit 1 if docs/isa.md tables differ from isa.py",
    )
    ap.add_argument(
        "--write",
        action="store_true",
        help="update docs/isa.md in place",
    )
    args = ap.parse_args()
    path = ROOT / "docs" / "isa.md"
    doc = path.read_text()
    expected = generated_tables_markdown()
    expected_cfg = generated_cfg_markdown()
    if args.check:
        try:
            found = tables_in_doc(doc)
            found_cfg = cfg_tables_in_doc(doc)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 1
        if found != expected:
            print("docs/isa.md tables out of sync with sw/tick/isa.py", file=sys.stderr)
            return 1
        if found_cfg != expected_cfg:
            print("docs/isa.md CFG v2 map out of sync with sw/tick/cfg2.py", file=sys.stderr)
            return 1
        print("OK: docs/isa.md matches isa.py and cfg2.py")
        return 0
    if args.write or not args.check:
        new = mark_v02_superseded(patch_doc(doc))
        new = patch_cfg_section(new)
        path.write_text(new if new.endswith("\n") else new + "\n")
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
