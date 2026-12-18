# Gate 2 report: core, IMEM, DMEM, lane interface (Tick v2)

Requirements 0.2.8, §12.3 gate 2: CON-01/02/07/08, CORE, IMEM, DMEM. All RTL,
properties and tests written by Claude. Commits are local on branch `g1-0`
(gate 1 plus gate 2), not pushed.

## What was built

| File | Block |
|---|---|
| `src/v2/tk2_core.sv` | Two-thread barrel core, X stage (§4, ISA v1.0 §4a). One next-state process in the ISS order: ERR.MAP, enable edge (CORE-12), parity, RUN, traps of both lanes (CORE-08), wake check (CORE-07), execute. Lane requests and SIG are registered (CON-02); FIFO pop/push, DMEM store and configuration write are strobes of the X cycle, applied at the edge. |
| `src/v2/tk2_imem.sv` | 128 x 16 IMEM, one synchronous read port shared by fetch and host read (IMEM-01). Parameter `LATCH`: flip-flop array or latch array behind the same interface (IMEM-06). |
| `src/v2/tk2_dmem.sv` | 64 x 8 DMEM, one port, combinational read, write at the edge (DMEM-01/02/04). |
| `src/v2/tk2_cluster.sv` | Gate 2 top: core + IMEM (latch array) + DMEM + the gate 1 lanes and pin unit. Configuration bytes, FIFO status and host memory ports are inputs until gate 3. |

Fetch (CORE-02): the word for the X of cycle c+1 is read at the end of cycle c
from the next-state PC of the other thread, so a branch has no penalty and the
read register always holds the word at the slot thread's PC.

## Result

| Check | Command | Result |
|---|---|---|
| Lint (SYS-08) | `make lint-v2` | Verilator `-Wall` clean on every module; Yosys (slang) `check -assert` clean on `tk2_lanes` and `tk2_cluster` |
| Shadow lockstep, every model test | `make test-shadow` | Core + IMEM + DMEM + lanes against the ISS: 439 tests pass; 431 compared clean, **0 mismatched**, 8 not compared (they never step a chip); 906,209 cycles. Per cycle: every thread state field, issued requests, SIG, enables, parity, FIFO/DMEM/config strobes, all 64 DMEM bytes, and every gate 1 lane and pad output |
| Whole-ISA random lockstep, 3 seeds | `verification/rtl2/test_random_lockstep_g2.py` | 126,000 cycles, **0 mismatches**; random programs on both threads with every instruction, raw random words (reserved and illegal encodings, computed jumps), host FIFO traffic, enable toggles, RUN gaps, shared pins. VER-05 core goals all reached: both lanes tick together, trap in one thread while the other posts, SIG before and during WAIT, back-to-back DMEM traffic from both threads, push-pull conflicts, enable while the other thread runs |
| Core formal (VER-02) | `tk2_core.sby prove`, `cover` | **PASS, unbounded** (PDR, about 10 s). 45 assertions: CON-01, CORE-02/03/06/07/08/10/11/12, DMEM-01/04, the core side of CON-08, and the gate 1 lane assumptions (`lane_assume`) now **asserted** on both request ports. The instruction word is free in every cycle. 10/10 covers reached |
| Core mutants | `make mutate-v2` | **10/10 killed** by the unbounded proof (timed SET without credit, trap not squashing X, wrong fetch thread, disabled thread executing, wake missed, wrong LDM/STM base field, enable edge not loading START_PC, PULL popping an empty FIFO, SIG to the sender, illegal tick-WAIT reaching the lane) |
| Memory unit test | `verification/rtl2/test_mem_units.py` | IMEM flip-flop and latch arrays equal a reference model in every cycle over 20,000 random cycles, with a reset in the middle (IMEM-01/05/06, DMEM-01/02/04/05). The testbench fails on a broken IMEM |
| Gate 1 proofs, re-run | `make formal-v2` | all PASS (see below) |
| CORE-14, X stage | `make synth-v2` (`tk2_core_sta`) | **4.45 ns** at the slow corner (requirement ≤ 12 ns), pre-layout |
| Cluster area and timing | `make synth-v2` (`tk2_cluster`) | 312,669 µm², **44.6 %** of the usable 8x4 area (59.4 % of the former 6x4); longest path 12.7 ns (in the lane), slack 7.3 ns |

Traceability: `docs/v2/g2-trace.md`, 0 gate 2 IDs without a named test or
property. IMEM-02/03/04 and DMEM-03 are host-link behaviour and are verified
in gate 3; DMEM-06 is the ISA doc convention (gate 5 demos).

## Decisions for you

- **G2-Q1, illegal encodings.** Four encodings of defined opcodes are never
  emitted by the assembler: `WAIT.Q` with TICK, a tick-`WAIT` with rearm or
  idle, `XFER` mode 3, and `XFER` out/both with n > 8. The ISS used to raise
  an exception on two of them and pass the others to the lane, which the lane
  proof assumes never happens. Applied: all four execute like a reserved
  opcode (NOP + sticky `ERR.ILL`, CORE-13), in the ISS and the RTL, so no
  illegal request can reach a lane; the core proof asserts this. Test
  `test_CORE13_G2Q1_illegal_encodings_run_as_reserved` (fails on the old ISS).
  Suggest adding this sentence to CORE-13.
- **G2-Q2, IMEM as a latch array.** As flip-flops the IMEM alone is 167,755
  µm² (23.9 % of the usable 8x4 area); as a latch array (IMEM-06) it is 94,455 µm²
  (13.5 %). The cluster uses the latch array; the unit test shows both behave
  the same in every cycle. It is the only place where `clk` reaches a data path
  (the latch enable), allowed by SYS-02's IMEM-06 exception, and it needs a
  hold check in gate 4. Area budget so far (of the usable 8x4 area): lanes 20.6 %, IMEM 13.5 %, DMEM
  5.5 %, core 4.9 %, total 44.6 %. Gate 3 adds configuration storage (512 bits),
  four 8-deep FIFOs and the host link (measured in gate 3: 10.7 %). If it gets
  tight, DMEM can also become a latch array (about 2 % saved).

## Harness changes

- `verification/rtl2/shadow`: level `g2` (`layout2.py`, `gen_top2.py`,
  `shadow2.py`) wraps `tk2_cluster`; `TICK_SHADOW=g1` still compares the
  lanes alone. IMEM is loaded through a backdoor (the host link is gate 3);
  DMEM is compared in full every cycle; a DMEM difference is accepted as a
  host write only while no thread is enabled (decision D3).
- Fixed a harness hang: with several Verilator models in one process, the
  model destructor used a freed context. `model.cpp` now sets the thread's
  context before building or freeing a model. Builds are serialised with a
  file lock so parallel test runs can share `build/`.

## Re-run of the gate 1 proofs

The lane RTL did not change in gate 2; `tk2_pkg.sv` gained the core types.
All re-run on the final gate 2 sources: lane BMC depth 16 **PASS**, lane
covers **PASS** (13/13), timer BMC depth 30 **PASS**, pins **PASS** unbounded,
core prove and covers **PASS**. The gate 1 lane mutants are unaffected (no
lane change) and were not re-run.

## Scope and limits

- The core proof runs the core with the real DMEM and free lanes, FIFOs and
  configuration. Lane outputs are unconstrained beyond their widths, which is
  stronger than needed except for CON-08: the bound there combines the core
  property (a wake visible in the slot executes in that slot) with the lane
  keeping WAKE as a level until the next wait is accepted.
- Timing is a pre-layout ABC estimate; latch timing (IMEM) is gate 4.
- Gate 3 builds: traps to the core end to end (CON-09, EV-06/07),
  configuration storage, host link, FIFOs and the chip top.
