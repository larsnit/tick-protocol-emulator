"""CFG-07 map and ISS-06 linker (G0-2 step 0)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tick.assembler import link_threads
from tick.cfg2 import (
    CFG_BYTES,
    Cfg2,
    EventCfg,
    ThreadCfg,
    cfg_map_markdown,
)
from tick.isa import ID_V2, IMEM_WORDS, PinMode

ROOT = Path(__file__).resolve().parents[2]


def test_CFG07_map_roundtrip_every_field():
    th0 = ThreadCfg(
        pinmap=[7, 6, 5, 4],
        pinmode=[int(PinMode.PUSHPULL), int(PinMode.OPENDRAIN), int(PinMode.INPUT), int(PinMode.PUSHPULL)],
        pinidle=[0, 1, 0, 1],
        dout_lp=3,
        din_lp=2,
        clk_lp=1,
        msb_first=False,
        clk_en=True,
        cpol=True,
        cpha=True,
        clk_follow=True,
        tick_source=1,
        tick_on_rise=False,
        tick_pin=0,
        miss_policy=3,
        default_byte=0xA5,
        per_fp=0x12345,
        phase=0xABCD,
        start_pc=0x55,
        miss_vec=0x66,
        events=[
            EventCfg(kind=8, pin=1, qual=2, trap=True, vector=0x11, latched=True),
            EventCfg(kind=3, pin=0, qual=1, trap=False, vector=0x22, latched=False),
            EventCfg(kind=2, pin=3, qual=0, trap=True, vector=0x33, latched=True),
            EventCfg(kind=0, pin=2, qual=3, trap=False, vector=0x44, latched=False),
        ],
        glitch=0b1010,
        ev_latch=0,  # derived from events.latched on pack
        smp_dly=9,
        drv_dly=0x2A,
        oe_gate_mask=0xC,
        oe_gate_ev=2,
        arb_trap=True,
        arb_vec=0x77,
    )
    th1 = ThreadCfg(start_pc=0x10, miss_vec=0x20, per_fp=16, default_byte=0x5A)
    cfg = Cfg2(enable=0b11, ctrl=0x2D, linkerr=0x05, threads=[th0, th1])
    raw = cfg.to_bytes()
    assert len(raw) == CFG_BYTES
    assert raw[0x05] == ID_V2
    back = Cfg2.from_bytes(raw)
    assert back.enable == 0b11
    assert back.ctrl == 0x2D
    assert back.linkerr == 0x05
    b0, b1 = back.threads
    assert b0.pinmap == [7, 6, 5, 4]
    assert b0.pinmode == th0.pinmode
    assert b0.pinidle == [0, 1, 0, 1]
    assert b0.dout_lp == 3 and b0.din_lp == 2 and b0.clk_lp == 1
    assert b0.msb_first is False and b0.clk_en is True
    assert b0.cpol and b0.cpha and b0.clk_follow
    assert b0.tick_source == 1 and b0.tick_on_rise is False and b0.tick_pin == 0
    assert b0.miss_policy == 3 and b0.default_byte == 0xA5
    assert b0.per_fp == 0x12345 and b0.phase == 0xABCD
    assert b0.start_pc == 0x55 and b0.miss_vec == 0x66
    assert b0.glitch == 0b1010
    assert b0.ev_latch == 0b0101  # events 0 and 2 latched
    assert b0.smp_dly == 9 and b0.drv_dly == 0x2A
    assert b0.oe_gate_mask == 0xC and b0.oe_gate_ev == 2
    assert b0.arb_trap and b0.arb_vec == 0x77
    for i, e in enumerate(th0.events):
        got = b0.events[i]
        assert got.kind == e.kind and got.pin == e.pin and got.qual == e.qual
        assert got.trap == e.trap and got.vector == e.vector
        assert got.latched == e.latched
    assert b1.start_pc == 0x10 and b1.default_byte == 0x5A
    # reserved bytes stay 0
    assert raw[0x08] == 0 and raw[0x1E + 0x10] == 0


def test_CFG07_doc_matches_cfg2():
    from scripts.gen_isa_tables import cfg_tables_in_doc, generated_cfg_markdown

    doc = (ROOT / "docs" / "isa.md").read_text()
    assert cfg_tables_in_doc(doc) == generated_cfg_markdown()
    assert cfg_map_markdown() == generated_cfg_markdown()


def test_ISS06_link_two_files_same_labels():
    t0 = """
    start: LDI r0, 1
    idle:  JMP AL, idle
    """
    t1 = """
    start: LDI r0, 2
    idle:  JMP AL, idle
    """
    img = link_threads([t0, t1])
    assert img.symbols["t0_start"] == 0
    assert img.symbols["t1_start"] == 2
    assert img.symbols["t0.idle"] == 1
    assert img.symbols["t1.idle"] == 3
    assert img.symbols["t0.start"] == 0
    assert img.symbols["t1.start"] == 2
    assert len(img.words) == 4


def test_ISS06_image_too_large_rejected():
    # 65 NOPs each → 130 words > 128
    big = "\n".join(["NOP"] * 65)
    with pytest.raises(ValueError, match="too large|too long|IMEM"):
        link_threads([big, big])
