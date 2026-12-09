"""ISA v1.0 encodings, assembler rejects, and doc/table sync (G0-1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tick.assembler import assemble, assemble_image
from tick.isa import (
    DMEM_BYTES,
    IMEM_WORDS,
    L_IN,
    L_IN_FILTERED,
    L_OUT,
    N_THREADS,
    AluiFn,
    ErrBit,
    EventKind,
    JmpCond,
    Op,
    Spr,
    WaitTc,
    decode,
    decode_alu,
    decode_alui,
    decode_in,
    decode_jmp,
    decode_ldi,
    decode_ldm_stm,
    decode_mfs,
    decode_mts,
    decode_pull,
    decode_push,
    decode_set,
    decode_wait,
    decode_xfer,
    encode_alu,
    encode_alui,
    encode_in,
    encode_jmp,
    encode_ldi,
    encode_ldm,
    encode_mfs,
    encode_mts,
    encode_pull,
    encode_push,
    encode_set,
    encode_stm,
    encode_wait,
    encode_xfer,
)

ROOT = Path(__file__).resolve().parents[2]


def test_ISA_constants_v1():
    assert IMEM_WORDS == 128
    assert N_THREADS == 2
    assert DMEM_BYTES == 64
    assert L_OUT == 1
    assert L_IN == 2
    assert L_IN_FILTERED == 3
    assert Spr.SIG == 15
    assert ErrBit.ILL == 6
    assert EventKind.SIG == 8
    assert Op.LDM == 0b1011
    assert Op.ALUI == 0b1100
    assert AluiFn.ADD == 0 and AluiFn.AND == 1 and AluiFn.XOR == 2 and AluiFn.CMP == 3


def test_ISA_roundtrip_set():
    for timed in (False, True):
        for oe in (False, True):
            for mask in range(16):
                for val in range(16):
                    w = encode_set(timed, oe, mask, val)
                    d = decode_set(w)
                    assert d == {"timed": timed, "oe": oe, "mask": mask, "val": val}
                    assert encode_set(**d) == w
                    assert decode(w)["op"] == Op.SET


def test_ISA_roundtrip_in():
    for timed in (False, True):
        for lp in range(4):
            w = encode_in(timed, lp)
            d = decode_in(w)
            assert d == {"timed": timed, "lp": lp}
            assert encode_in(**d) == w
            assert decode(w)["op"] == Op.IN


def test_ISA_roundtrip_wait():
    for tc in range(4):
        for evmask in range(32):
            for q in (False, True):
                w = encode_wait(tc, evmask, q=q)
                d = decode_wait(w)
                assert d == {"tc": tc, "evmask": evmask, "q": q}
                assert encode_wait(d["tc"], d["evmask"], q=d["q"]) == w
                top = decode(w)
                assert top["op"] == Op.WAIT
                assert top["q"] is q


def test_ISA_roundtrip_jmp():
    for cond in range(16):
        for addr in range(128):
            w = encode_jmp(cond, addr)
            d = decode_jmp(w)
            assert d == {"cond": cond, "addr": addr}
            assert encode_jmp(**d) == w
            assert decode(w)["addr"] == addr
            assert decode(w)["op"] == Op.JMP


def test_ISA_roundtrip_ldi():
    for rd in range(4):
        for imm in range(256):
            w = encode_ldi(rd, imm)
            d = decode_ldi(w)
            assert d == {"rd": rd, "imm": imm}
            assert encode_ldi(**d) == w
            assert decode(w)["op"] == Op.LDI


def test_ISA_roundtrip_alu():
    for fn in range(8):
        for rd in range(4):
            for rs in range(4):
                w = encode_alu(fn, rd, rs)
                d = decode_alu(w)
                assert d == {"fn": fn, "rd": rd, "rs": rs}
                assert encode_alu(**d) == w
                assert decode(w)["op"] == Op.ALU


def test_ISA_roundtrip_xfer():
    for rs in range(4):
        for n in range(1, 17):
            for mode in range(3):
                if mode in (0, 2) and n > 8:
                    continue
                w = encode_xfer(rs, n, mode)
                d = decode_xfer(w)
                assert d == {"rs": rs, "n": n, "mode": mode}
                assert encode_xfer(**d) == w
                assert decode(w)["op"] == Op.XFER


def test_ISA_roundtrip_pull():
    for rd in range(4):
        for nb in (False, True):
            w = encode_pull(rd, nb)
            d = decode_pull(w)
            assert d == {"rd": rd, "nb": nb}
            assert encode_pull(**d) == w
            assert decode(w)["op"] == Op.PULL


def test_ISA_roundtrip_push():
    for rs in range(4):
        for tag in range(4):
            w = encode_push(rs, tag)
            d = decode_push(w)
            assert d == {"rs": rs, "tag": tag}
            assert encode_push(**d) == w
            assert decode(w)["op"] == Op.PUSH


def test_ISA_roundtrip_mfs():
    for rd in range(4):
        for spr in range(16):
            w = encode_mfs(rd, spr)
            d = decode_mfs(w)
            assert d == {"rd": rd, "spr": spr}
            assert encode_mfs(**d) == w
            assert decode(w)["op"] == Op.MFS


def test_ISA_roundtrip_mts():
    for rs in range(4):
        for spr in range(16):
            w = encode_mts(rs, spr)
            d = decode_mts(w)
            assert d == {"rs": rs, "spr": spr}
            assert encode_mts(**d) == w
            assert decode(w)["op"] == Op.MTS


def test_ISA_roundtrip_ldm():
    for rd in range(4):
        for rb in range(4):
            for off in range(64):
                w = encode_ldm(rd, rb, off)
                d = decode_ldm_stm(w)
                assert d == {"store": False, "reg": rd, "rb": rb, "off": off}
                assert encode_ldm(d["reg"], d["rb"], d["off"]) == w
                top = decode(w)
                assert top["op"] == Op.LDM
                assert top["store"] is False


def test_ISA_roundtrip_stm():
    for rs in range(4):
        for rb in range(4):
            for off in range(64):
                w = encode_stm(rs, rb, off)
                d = decode_ldm_stm(w)
                assert d == {"store": True, "reg": rs, "rb": rb, "off": off}
                assert encode_stm(d["reg"], d["rb"], d["off"]) == w
                top = decode(w)
                assert top["op"] == Op.LDM
                assert top["store"] is True


def test_ISA_roundtrip_alui():
    for fn in range(4):
        for rd in range(4):
            for imm in range(256):
                w = encode_alui(fn, rd, imm)
                d = decode_alui(w)
                assert d == {"fn": fn, "rd": rd, "imm": imm}
                assert encode_alui(**d) == w
                assert decode(w)["op"] == Op.ALUI


def test_ISA03_rejects_waitq_with_tick():
    with pytest.raises(ValueError, match="[Tt]ick"):
        assemble("WAIT.Q tick\nhang: JMP AL, hang\n")
    with pytest.raises(ValueError, match="[Tt]ick"):
        assemble("WAIT.Q ev0|tick, stop\nhang: JMP AL, hang\n")


def test_ISA03_rejects_ldm_stm_off_over_63():
    with pytest.raises(ValueError, match="off"):
        assemble("LDM r0, [r1+64]\n")
    with pytest.raises(ValueError, match="off"):
        assemble("STM r0, [r1+100]\n")


def test_ISA03_rejects_label_ge_128():
    lines = [f"l{i}: NOP" for i in range(128)]
    lines.append("bad: JMP AL, bad")
    with pytest.raises(ValueError, match="128|label|long|IMEM"):
        assemble("\n".join(lines) + "\n")


def test_ISA03_accepts_wait_empty_mask_idle():
    words = assemble("WAIT 0, idle\nhang: JMP AL, hang\n")
    d = decode(words[0])
    assert d["op"] == Op.WAIT
    assert d["evmask"] == 0
    assert d["tc"] == WaitTc.IDLE
    assert d["q"] is False


def test_ISA03_accepts_waitq_and_mem_and_alui():
    src = """
    start: WAIT.Q ev0, stop
           LDM   r0, [r1]
           LDM   r2, [r3+7]
           STM   r0, [r1+63]
           ADDI  r0, 1
           ANDI  r1, 0xFF
           XORI  r2, 0x0F
           CMPI  r3, 0
           MTS   SIG, r0
           JMP   AL, start
    """
    words = assemble(src)
    assert decode(words[0])["q"] is True
    assert decode(words[1])["store"] is False and decode(words[1])["off"] == 0
    assert decode(words[2])["off"] == 7
    assert decode(words[3])["store"] is True and decode(words[3])["off"] == 63
    assert decode(words[4])["op"] == Op.ALUI and decode(words[4])["fn"] == AluiFn.ADD
    assert decode(words[5])["fn"] == AluiFn.AND
    assert decode(words[6])["fn"] == AluiFn.XOR
    assert decode(words[7])["fn"] == AluiFn.CMP
    assert decode(words[8])["spr"] == Spr.SIG


def test_ISS05_two_thread_image_symbols():
    img = assemble_image(
        """
        t0_start: LDI r0, 1
                  JMP AL, t0_start
        t1_start: LDI r0, 2
                  JMP AL, t1_start
        """
    )
    assert img.symbols["t0_start"] == 0
    assert img.symbols["t1_start"] == 2
    assert len(img.words) == 4


def test_ISA_v1_programs_still_assemble():
    programs = sorted((ROOT / "sw" / "programs").glob("*.asm"))
    assert programs, "expected sw/programs/*.asm"
    for path in programs:
        words = assemble(path.read_text())
        assert 1 <= len(words) <= IMEM_WORDS, path.name


def test_ISS04_isa_doc_matches_isa_py():
    from scripts.gen_isa_tables import generated_tables_markdown, tables_in_doc

    doc = (ROOT / "docs" / "isa.md").read_text()
    assert "superseded by v1.0" in doc.lower() or "Superseded by v1.0" in doc
    expected = generated_tables_markdown()
    found = tables_in_doc(doc)
    assert found == expected, "docs/isa.md ISA v1.0 tables out of sync with sw/tick/isa.py; run scripts/gen_isa_tables.py"
