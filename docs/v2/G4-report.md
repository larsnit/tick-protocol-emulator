# Gate 4 report: harden (Tick v2)

Requirements 0.2.8, §12.3 gate 4: SYS-07, PERF-01, VER-07. All RTL, scripts,
tests and flow settings written by Claude. Commits are local on branch `g1-0`,
not pushed.

## What changed

| Area | Change |
|---|---|
| Tiny Tapeout top | `tt_um_larsnitschke_tick` is now the v2 chip: new wrapper `src/v2/tt_um_larsnitschke_tick.sv` around `tk2_chip`. The v1 top is renamed `tick_v1_top` (`src/tick_v1_top.sv`) and stays for the v1 tests. `info.yaml` lists the v2 sources (wrapper first: tt_tool reads its ports without the package) and the v2 pinout. |
| Workflows | `gds.yaml`, `docs.yaml`, `fpga.yaml` follow the template main branch (`@ttihp27a` actions, checkout v7); the GL test runs `verification/gl2`. |
| Flow config (`src/config.json`) | `USE_SLANG` (SystemVerilog packages); synthesis and place-and-route for the slow corner with a 2 ns setup margin; post-global-route repair and long-wire buffering (see Timing). Everything below the template's "do not change" line is the template's. |
| IMEM | Flip-flops instead of the latch array (G2-Q2 reversed, IMEM-06 is a C requirement): clock-tree synthesis treated the 128 latch-row enables (`we & addr & !clk`) as clocks, built 128 small clock trees, and global routing failed (GRT-0228, one edge at 100x capacity). The flip-flop array costs about 73,000 µm² more and removes the only place where `clk` reached a data path (SYS-02 now has no exception). |
| Lane timer | `tk2_timer.sv` computes the counting step for its three possible starting points (keep, start, resync) from registers and configuration only; the late lane commands only select. Proven equivalent to the gate 3 timer with Yosys (`equiv_make` / `equiv_induct`, 132/132 cells). |
| PIN-07 fix | See the escape analysis below. |
| Pin-level tests | `verification/gl2`: the same cocotb tests on the RTL (`make test-pins`) and on the post-route netlist (`make test-gl`, and the GDS action's GL test). |
| Setup-order test | `verification/rtl2/test_setup_order.py`, checked against the spec (below). |

## Result

Final layout: run 8 (`runs/r8`, not committed; reproduce with `tt_tool.py --create-user-config` and `--harden --pdk ihp-sg13cmos5l`
or the GDS action). 8x4 tiles, IHP sg13cmos5l, signoff STA after RCX
parasitic extraction.

| Check | Corner | 50 MHz (20 ns) | 60 MHz (16.667 ns, board clock) |
|---|---|---|---|
| Setup slack (PERF-01: ≥ 2 ns slow) | slow 1.08 V 125 °C | **+2.68 ns** | -0.65 ns (24 endpoints) |
| Setup slack | typical 1.20 V 25 °C | +8.98 ns | +5.64 ns |
| Setup slack | fast 1.32 V -40 °C | +12.69 ns | +9.36 ns |
| Hold slack (all corners) | worst: fast | +0.098 ns, 0 violations | same |
| Fmax at the slow corner | | 57.7 MHz | |

| Layout | Value |
|---|---|
| Utilisation (SYS-07: ≤ 70 %) | 53.3 % (std cells 643,845 µm², of which 121,380 µm² timing-repair buffers) |
| Detailed-route DRC | 0 (743 at iteration 0, clean after 4) |
| Antenna violations | 0 |
| Max slew / max cap violations | 0 / 0 |
| Critical disconnected pins | 0 |
| LVS (Netgen, PDK setup) | circuits match uniquely: 0 device, net, pin or property differences |
| DRC, KLayout PDK deck (`ihp-sg13cmos5l.drc`, the deck the TT precheck runs) | **0 violations** over 333 rules (48 min here) |
| DRC, Magic (second opinion; not part of the IHP precheck) | did not finish on this machine (stopped after more than 1 h, twice); the GDS action runs it in the full flow |
| Tiny Tapeout precheck (tt-support-tools, IHP sg13cmos5l) | **all green**: pin labels, zero area, KLayout checks, pins, boundary, layers, cell names, analog pins, Verilog syntax; its SG13CMOS5L DRC is the KLayout run above |
| Power, typical | 19.4 mW |

At 60 MHz the chip has 5.6 ns of slack at typical conditions; only the slow
corner (1.08 V, 125 °C) fails, by 0.65 ns. PERF-01 is a 50 MHz requirement,
so this is a note, not a failure: on the board at room temperature and
nominal supply, 60 MHz has a wide margin.

How the slow corner got from -1.56 ns to +2.68 ns:

| Run | Change | Slow-corner setup |
|---|---|---|
| 3 | template settings, typical-corner synthesis | -1.47 ns (lane timer, IMEM read data from config bits) |
| 5 | timer restructured; synthesis and placement for the slow corner | -1.56 ns (600 µm nets on weak gates; global-route estimate +4.55) |
| 6 | buffer wires above 400 µm; repair after global routing | +0.65 ns |
| 7 | IMEM fetch address no longer waits for the config check; margin 2.5 ns | -0.63 ns (pin map into lane 1) |
| 8 | timing-driven placement | **+2.68 ns** |

Local tool notes: OpenROAD 26Q4 here rejects multi-corner place-and-route
(STA-0103), so place-and-route optimises the slow corner only; signoff STA
covers all three corners. The GDS action uses the template's tool versions.

| Check | Command | Result |
|---|---|---|
| Lint (SYS-08) | `make lint-v2` | clean |
| ISS tests | `pytest verification/model2` | 440 pass (439 + the new PIN-06/07 test) |
| Shadow lockstep, SoC level | `make test-shadow` | 440 pass, 432 clean, **0 mismatched**, 906,223 cycles |
| RTL harness + full chip over SPI | `make test-rtl2` | 42 pass, 1 skipped (38 before plus the 4 setup-order parts) |
| Setup order against the spec | `test_setup_order.py` | **120/120 orders pass**; fails at the first order with the old ISS and RTL |
| Formal | `make formal-v2` | 12/12 PASS (timer, pins, lane BMC and cover, core, host link, SoC, FIFO) |
| Pin-level tests, RTL | `make test-pins` | 3/3 pass |
| Pin-level tests, post-route netlist (VER-07) | `make test-gl` | 3/3 pass on the run 8 routed netlist (zero-delay, about 6 min) |
| v1 tests after the rename | `make test-rtl` | 50 of 96 pass, the same 46 fail at commit 63a2390 without the rename (not a gate 4 regression; v1 is retired) |

The gate-level simulation needs one workaround: Icarus 12 does not drive the
`delayed_*` signals of `$setuphold` / `$recrem`, which the IHP flip-flop and
latch models clock through, so every flip-flop stayed X.
`verification/gl2/cells_for_icarus.py` makes a copy of the cell models with
`assign delayed_X = X;` for those signals (zero-delay functional simulation).

## Escape analysis: the RUN/ENABLE pin bug

**The bug.** A thread enabled while `CTRL.RUN` = 0 never showed its idle drive
(PIN-07) once RUN went to 1. Its push-pull and open-drain-low pins stayed
undriven until the program itself drove them, so a UART TX line floated
instead of idling high. Fixed in gate 4 in both the ISS (`sw/tick/lane2.py`)
and the RTL (`src/v2/tk2_lane.sv`): while RUN = 0 the lane is frozen and
keeps its output-enable state, and the pin unit gates every OE with RUN
(PIN-06), as it already did.

**Root cause.** A misreading of PIN-06 ("all pins while RUN = 0 have OE = 0")
as "clear the lane's OE state" rather than "hide it at the pads". The same
person (Claude) wrote both the ISS and the RTL from the same reading, so the
two agreed with each other.

**Why each check missed it.**

| Check | Why it could not see it |
|---|---|
| Shadow lockstep (g1, g2, g3, 906k cycles) | Compares RTL with the ISS every cycle. Both had the bug, so they agreed. Lockstep finds implementation errors, not specification errors shared by both. |
| ISS model tests (440) | Written from the spec, but every bring-up used `boot()`, which sets ENABLE and RUN in the same cycle. The order "enable, then RUN later" was never tested. `test_PIN06_*` only checked the half of PIN-06 that says OE is 0 while RUN = 0. |
| Full-chip SPI tests (gate 3) | `echo_chip()` does enable first and RUN second (the buggy order), but the echo program uses input-only pins, so there was no output enable to lose. |
| Random lockstep (`test_random_lockstep`) | Drops RUN for single cycles, but again only against the ISS, and a program that drives a pin restores its OE, which hides the loss. |
| Formal (pins, lane) | The pin property is `!run -> pad_oe == 0`: the safety half of PIN-06. No property states the liveness half of PIN-07 (after an enable and RUN = 1, a push-pull pin is driven), and the lane is proved with `run` free but without that property. |
| Mutation testing | Mutants are RTL changes that the tests should notice. A spec misreading present in the reference model is invisible to it by construction. |

**What found it.** The gate 4 pin-level test (`verification/gl2`), which
decodes UART at the pads and expects TX to idle high. Its expected values come
from the bytes the test sends and the protocol, not from the ISS.

**What was added.**

- `verification/rtl2/test_setup_order.py`: the five host setup steps (CFG,
  IMEM load, ENABLE, RUN, SOFT_RESET) in all 120 orders on the full chip over
  SPI, with assertions written from the requirements (PIN-06, PIN-07,
  CORE-12, CFG-02, IMEM-02, FIFO-04, RUN pause and resume), not from the ISS.
  All 120 pass. With the old ISS and RTL restored, the first order already
  fails (`OE [0,0,0,1,...] != [1,1,1,1,...]`).
- `test_PIN06_07_enable_before_run_keeps_idle_drive` in the ISS tests.
- `verification/gl2`: pin-level tests that run unchanged on the RTL and on
  the post-route netlist.

## Other places where only the model defined the behaviour

Searched for rules where the requirements are silent or contradictory and the
ISS made the choice that the RTL then copied (the class of the PIN-07 bug):

1. **What SOFT_RESET resets.** Requirements: FIFO-04 only ("soft reset clears
   all FIFOs"). ISS and RTL: FIFOs only. But `docs/isa.md` has a second,
   older table (the "Shared 0x00-0x0F" table after the PER/PHASE note) that
   says SOFT_RESET "clears queues, FIFOs, PC, flags, pending events; keeps
   IMEM and configuration", which is the v1 behaviour. Host software written
   from that table would expect the threads to restart. Suggestion: delete
   the old table and add to FIFO-04 "and nothing else; to restart a thread,
   clear and set its ENABLE bit (CORE-12)".
2. **What RUN = 0 does besides the pins.** The requirements define only
   PIN-06 and SYS-05. That the core executes nothing, lanes freeze, timers
   hold, and an enable edge seen while RUN = 0 still resets the thread
   (CORE-12) with its first X after RUN returns, is defined only by the ISS.
   The setup-order test now pins down the pin side and the pause/resume.
   Suggestion: one requirement sentence ("RUN = 0 freezes the core and all
   lanes in their current state; enable edges are still taken").
3. **Sticky errors and re-enable.** `ERR.CFG`, `ERR.MAP`, `ERR.ILL` are
   "sticky", and CORE-12 says an enable edge clears "registers, flags and
   wait state". The ISS reads "flags" as including the sticky error bits, so
   a CFG-02 error survives until the thread is re-enabled and is then
   cleared without a W1C. Suggestion: say so in CORE-12 or keep the error
   bits across the enable edge.

None of these changes behaviour today; they are open questions for the
requirements (G4-Q1..Q3).
