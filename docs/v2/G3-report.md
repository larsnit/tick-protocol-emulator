# Gate 3 report: traps, configuration, host link, FIFOs, full chip (Tick v2)

Requirements 0.2.8, §12.3 gate 3: CON-09, EV-06/07, CFG, HL, FIFO, VER-04/05/06,
plus the gate 2 IDs that waited for the host link (IMEM-02/03/04, DMEM-03).
All RTL, properties and tests written by Claude. Commits are local on branch
`g1-0` (gates 1 to 3), not pushed.

## What was built

| File | Block |
|---|---|
| `src/v2/tk2_cfg.sv` | Configuration storage: both 32-byte thread blocks with the CFG-07 field masks, ENABLE, CTRL, LINKERR (W1C, a new error wins over a clear), the read port for CFG_READ (status registers, ID 0x39, reserved bytes 0), the core's MTS/ECFG writes into the same bytes (CFG-05), the CFG-02 rejection (sets ERR.CFG), reset per CFG-04. |
| `src/v2/tk2_fifo.sv` | 8-deep FIFO with registered count/empty/full (FIFO-03), push and pop in one cycle when full keep occupancy (FIFO-02), clear for soft reset (FIFO-04). Four instances: host to thread {CMD, LAST, byte}, thread to host {TAG, data}. |
| `src/v2/tk2_soc.sv` | Everything below the host link: cluster + configuration + FIFOs, behind a host-operation port (one strobe per operation). IMEM/DMEM operations while a thread is enabled are rejected here (IMEM-02/03, D3). STATUS/IRQ sources, uo status. |
| `src/v2/tk2_hl_byte.sv` | Host link byte layer (HL-04): synchronisers, edge detect, shift in and out, byte strobes, STATUS loaded at CS_n fall. |
| `src/v2/tk2_hl_cmd.sv` | Host link command layer (HL-04): the v0.2 command set with the v2 commands of HL-02. Drives the SoC port. IMEM_READ fetches one byte ahead, PULL samples the TAGBYTE the cycle after a pop. |
| `src/v2/tk2_chip.sv` | Full chip with the Tiny Tapeout ports: `ui[0..2]` SCLK/MOSI/CS_n, `uo` = MISO, IRQ, RUN, ERR, MISS0, TICK0, MISS1, TICK1, `uio` protocol pins. The `tt_um_*` wrapper stays on v1 until v1 is retired (gate 4). |

Host-link commands (HL-02, docs/isa.md v0.2 otherwise unchanged):

| Code | Command | After CMD |
|---|---|---|
| 0x00 | NOP | status poll |
| 0x01 | CFG_WRITE | ADDR, D0, D1, ... (CTRL acts at CS_n rise) |
| 0x02 | CFG_READ | ADDR, dummy, then D0, D1, ... |
| 0x03 | IMEM_WRITE | WADDR (0-127), HI0, LO0, ... |
| 0x04 | IMEM_READ | WADDR, dummy, then HI0, LO0, ... |
| 0x05 | DMEM_WRITE | ADDR, D0, D1, ... (new) |
| 0x06 | DMEM_READ | ADDR, dummy, then D0, D1, ... (new) |
| 0x10-0x13 / 0x14-0x17 | PUSH to T0 / T1 | bytes; bit 1 CMD, bit 0 LAST on the final byte |
| 0x20 / 0x21 | PULL from T0 / T1 | dummy, then TAGBYTE, DATA, ... |

## Result

| Check | Command | Result |
|---|---|---|
| Lint (SYS-08) | `make lint-v2` | Verilator `-Wall` clean on every module including `tk2_chip`; Yosys (slang) `check -assert` clean on `tk2_lanes`, `tk2_cluster`, `tk2_chip` |
| Shadow lockstep, every model test, SoC level | `make test-shadow` (now `TICK_SHADOW=g3`) | 439 tests pass; 431 compared clean, **0 mismatched**, 8 not compared (they never step a chip); 906,209 cycles. Per cycle, in addition to gate 2: both configuration blocks, ENABLE, CTRL, LINKERR, the configuration read port swept over the whole map, the contents and counts of all four FIFOs (VER-04), RUN/ERR/IRQ/MISS/TICK. The protocol tests (UART, SPI x4 modes, I2C, with the bus models and checkers of `verification/bus`) are part of this run (VER-05/06) |
| Same run at gate 2 level | `TICK_SHADOW=g2` | 439 pass, 0 mismatched, 906,209 cycles |
| Full chip over SPI | `verification/rtl2/test_chip_spi.py` | **18 tests pass.** `tk2_chip` driven only through its pins by an SPI host model (mode 0, SCLK f/8 and f/10, random half-period jitter), in lockstep with the ISS every cycle; the operations the RTL decodes are mirrored into the ISS and every transaction is checked at the byte level (STATUS, read data, the operations it caused). Covers: every command, auto-increment, IMEM/DMEM/CFG round trips, a program loaded over SPI and echoing data on both threads, rejections while enabled, CFG-02, BADCMD, aborts mid-word and mid-pair, overflow, soft reset, per-thread IRQ, CFG-04 reset state, CFG-05, CFG-06, CFG-07 masks, and 3 seeds of random transaction mixes with random aborts |
| Host-link mutants | `make mutate-chip` | **9/9 killed** by the full-chip bench (wrong auto-increment, push to the wrong thread, no ABORTED, tag lost, no BADCMD, IMEM bytes swapped, T1 push decoded as bad, busy read data not zeroed, LAST lost) |
| Host-link formal | `tk2_hl.sby prove`, `cover` | **PASS, unbounded.** Byte + command layer with every input free (SPI pins at any speed). HL-05: a push to thread t only ever strobes FIFO t, with the command's CMD bit; LAST only at CS_n rise and only if requested. IMEM-04: an IMEM write only after the LO byte. PULL consumes only after the DATA byte of a valid pair. CTRL written only at CS_n rise. BADCMD/ABORTED only where defined. STATUS bits 1:0 = 01; MISO low between transactions. 6/6 covers |
| SoC formal | `tk2_soc.sby prove`, `cover` | **PASS, unbounded.** Real configuration and FIFOs, every cluster output free. HL-05: FIFO t grows and its storage changes only on a push to t; a dropped push sets OVERFLOW. LINKERR bits fall only by W1C. FIFO-04. IMEM/DMEM operations while busy never reach the memories and set IMEM_REJECTED. CFG-02 both ways. FIFO-03 status consistency. 4/4 covers |
| FIFO formal | `tk2_fifo.sby prove`, `cover` | **PASS, unbounded.** First in first out with a tracked entry (FIFO-01), FIFO-02, FIFO-03, FIFO-04 |
| Trap bound (CON-09) | `tk2_core.sby prove` | **PASS.** New core property: the first X of a trapped thread is the handler, in v+1 or v+2 (≤ v+4). The lane half (cancel, idle at v+1) is the gate 1 lane proof and PIN-07; end to end in `test_CON09_*` under the g3 shadow |
| Formal mutants | spot check | a FIFO that drops a push when full and popped, a drop that sets no OVERFLOW for T1, an IMEM write on the HI byte: all three fail their proofs |
| Area and timing | `make synth-v2` (`tk2_chip`) | **392,642 µm², 56.0 %** of the usable 8x4 area (usable = 70 % placement utilisation, so about 39 % of the die; 74.6 % of the former 6x4); longest path 13.2 ns, slack 6.8 ns (target ≥ 5) |

Area added by gate 3: configuration storage 35,298 µm², four FIFOs 29,276,
host link 10,602 (command 8,617, byte 1,985), so 75,176 µm² (10.7 % of usable 8x4).

Traceability: `docs/v2/g3-trace.md`, **0** gate 3 IDs without a named test or
property. HL-04 is a review item (two modules).

## Decisions for you

All applied as described; each is easy to change.

- **G3-Q1, soft reset.** FIFO-04 says soft reset clears the FIFOs; v1's
  SOFT_RESET also reset execution. Applied: FIFOs only, in the same cycle as the
  CTRL write (ISS and RTL). Threads keep running unless the host clears ENABLE.
- **G3-Q2, DMEM rejection bit.** LINKERR has four bits and no DMEM bit. A
  DMEM_READ/WRITE while a thread is enabled sets `IMEM_REJECTED` (bit 2); read
  data is 0.
- **G3-Q3, ISS defaults vs CFG-04.** `Cfg2()` in the ISS has convenience
  defaults (DEFAULT 0xFF, event kinds, pin idle 1) that differ from the CFG-04
  reset (all 0, PER_L 0x80). The RTL follows CFG-04; the chip bench starts from
  CFG-04 and `test_CFG04_reset_state` checks the RTL right after reset.
- **G3-Q4, TX_FULL in STATUS.** With two host-to-thread FIFOs, STATUS bit 4 is
  "any of them full" (per-thread room is in TX_FREE0/1). The alternative is "both
  full".
- **G3-Q5, "enabled" for CFG-02 and the IMEM/DMEM rejection** is the ENABLE
  register or the registered enable, so the one cycle after ENABLE is cleared is
  still protected.

## Harness changes

- Shadow level `g3` (`layout3.py`, `gen_top3.py`, `shadow3.py`): `tk2_soc`
  against the ISS; ISS host operations become port inputs of the same cycle;
  direct ISS API changes between steps (enable, run, linkerr, FIFO pokes) go
  through a backdoor. `Mismatch` now prints list values.
- Level `chip` (`layout_chip.py`, `gen_top3.py --chip`, `chip.py`): `tk2_chip`
  with hierarchical probes of the SoC and the host-operation port; `ChipBench`
  is the SPI host model plus the lockstep and the byte-level checks.
- ISS: `Chip.status_byte()` (HL-03) and `Chip.host_link_error()` (BADCMD,
  ABORTED from the link layer).

## Scope and limits

- Gate-level simulation (VER-07), post-route timing (PERF-01) and the latch
  hold check of the IMEM are gate 4, as is renaming `tk2_chip` into the
  `tt_um_*` wrapper.
- The SoC proof leaves the cluster free; the core-side FIFO rules (a disabled
  thread never touches its FIFOs, CORE-11) are in the core proof.
- Area is 56.0 % of the usable 8x4 area before place and route (the chip moved
  from 6x4 to 8x4 tiles on 18 Dec 2026). If it gets tight in gate 4, the DMEM
  latch array (about 2 %) is the next lever.
