![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Tick v2 — Protocol Emulator ASIC (Jane Street × Tiny Tapeout)

A **protocol emulator** is a small programmable pin engine: you load a short
program and it drives or samples wires on exact bit timing (UART, SPI, I2C, …)
without a general-purpose CPU in the loop. The [Jane Street × Tiny Tapeout
competition](https://blog.janestreet.com/protocol-emulator-asic-competition/)
asks for such an ASIC on a Tiny Tapeout tile.

**Tick** does the timing differently from RP2040 PIO. PIO gets bit timing by
counting instructions and padding paths; change the code path and the waveform
moves. Here, timed pin ops (`SET.T`, `IN.T`, each `XFER` bit, tick-`WAIT`) are
queued onto a **tick grid** (a fractional timer period, or an external clock
edge). The pin edge lands on its tick even if the program took a longer or
shorter path in between.

```
 clock:   |--|---|--|---|--|---|--|---|--|---
 ticks:        T0          T1          T2
 path A:  SET.T …………… (idle) ………          pin↓ on T0
 path B:  SET.T  NOP NOP NOP ………          pin↓ on T0   ← same edge time
 queue:   [SET.T] posted → waits for next free tick
```

ISA and host link: [docs/isa.md](docs/isa.md). Datasheet page:
[docs/info.md](docs/info.md). Gate reports: [docs/v2/](docs/v2/).

## Status

| Item | State |
|---|---|
| Architecture | two threads on one execute stage (even / odd cycles), one timing lane per thread |
| Golden model | Python ISS + assembler (`tick` package, `sw/tick/iss2.py`) |
| RTL | `src/v2/`, top `tt_um_larsnitschke_tick` around `tk2_chip` |
| Example programs | UART TX/RX, SPI controller / target / monitor, SPI target with command-dependent replies, I2C controller (arbitration, stretching) / target / monitor (`sw/programs/v2/`) |
| Host software | `tick.host2` Python API, `tickctl` CLI, RP2350 bridge for the demo board (`sw/host/`) |
| Harden (IHP sg13cmos5l, 8×4 tiles) | GDS builds; 53.3 % utilisation; DRC/LVS clean; Tiny Tapeout precheck green |
| Timing | 50 MHz signed off at the slow corner (+2.68 ns setup slack); hold met at all corners |
| Verification | gates 0–5 passed: see [Verification](#verification) |

## Quick start

```bash
git clone https://github.com/larsnit/tick-protocol-emulator && cd tick-protocol-emulator
python3 -m venv .venv && . .venv/bin/activate
pip install -e .

make test        # lint + ISS tests + harness self-tests + RTL pin tests
make test-v2     # everything: shadow lockstep, formal, mutants, pad-level performance, synthesis
make test-gl     # pin tests on the post-route netlist (needs PDK_ROOT + netlist)
make help        # all targets
```

The RTL needs Yosys with the slang plugin (`yosys -m slang`), Verilator, Icarus
Verilog and cocotb 2.

## How it works

- **Two threads, one datapath.** Thread 0 executes in even cycles, thread 1 in
  odd cycles. Each has a PC, four registers and flags; they share 128 words of
  instruction memory and 64 bytes of data memory.
- **A lane per thread** does the timing: a timer with a fractional period, a
  queue of timed operations that act exactly on their tick, a bit engine with
  an optional protocol clock (CPOL/CPHA) or one that follows an external clock
  (I2C stretching), and four event selectors (levels, edges, host data) that
  wake the thread or trap it. If the program falls behind, `MISS` is raised
  and a per-thread policy applies (flag, trap, send a default byte, stretch).
- **Pins.** Each thread owns four logical pins, mapped to any of the eight
  `uio` pads as input, push-pull or open-drain, with an idle level. A pad
  change reaches the program 2 cycles later; an output change reaches the pad
  1 cycle after its tick.
- **Host link.** SPI mode 0, SCLK up to f_clk/8. The host loads the program
  and configuration, starts and stops threads, and exchanges bytes with each
  thread through two 8-deep FIFOs per thread.

### Example: `sw/programs/v2/uart_tx.asm`

```
idle:  WAIT   ev0              ; timer stopped: waiting here is normal idle
       PULL   r0
frame: SET.T  tx=0             ; first timed op starts the timer: tick k = start bit
       XFER   r0, 8, out       ; ticks k+1..k+8 = data bits, LSB first
       SET.T  tx=1             ; tick k+9 = stop bit
       JMP    HE, done         ; no more data?
       PULL   r0               ; next byte, fetched during the data bits
       JMP    frame            ; next start bit on tick k+10: no gap
done:  WAIT   tick, stop       ; consume tick k+10 (end of stop bit), then stop: no MISS
       JMP    idle
```

## Pinout (Tiny Tapeout)

| Pins | Direction | Signal |
|---|---|---|
| `ui[0]` | in | SCLK (host link) |
| `ui[1]` | in | MOSI (host link) |
| `ui[2]` | in | CS_n (host link, active low) |
| `ui[3..7]` | in | reserved (tie low) |
| `uo[0]` | out | MISO (host link) |
| `uo[1]` | out | IRQ |
| `uo[2]` | out | RUN |
| `uo[3]` | out | ERR |
| `uo[4]` / `uo[6]` | out | MISS of thread 0 / 1 |
| `uo[5]` / `uo[7]` | out | TICK of thread 0 / 1 |
| `uio[7:0]` | bidir | protocol pins (four logical pins per thread, mapped by configuration) |

## Performance (RTL at its pins, f_clk = 50 MHz)

| Protocol | Rate |
|---|---|
| SPI controller | SCLK f/4 (12.5 MHz) in all modes; reads at f/4 with sample delay |
| SPI target | SCLK f/10, f/8 with 10 ns setup; reply bit 7 on MISO 3 cycles after CS falls |
| I2C target / controller | 400 kHz without stretching, 1 MHz with stretching |
| UART | full duplex up to f/16 (3.1 Mbaud) in 8-byte bursts; 2 Mbaud sustained both ways through the host link |
| Host link | 614 kB/s pushes, 307 k entries/s pulls at SCLK f/10 |

Measured in gate 5 by `make test-perf`: the RTL chip as a black box, every
host byte over SPI, the ISS in lockstep. Details:
[docs/v2/G5-report.md](docs/v2/G5-report.md).

## Timing

Post-route signoff STA on IHP sg13cmos5l, 8×4 tiles, 20 ns constraint:

| Corner | Setup slack | Note |
|---|---|---|
| Slow (1.08 V / 125 °C) | +2.68 ns | Fmax ≈ 57.7 MHz |
| Typical (1.20 V / 25 °C) | +8.98 ns | +5.6 ns at 60 MHz |
| Fast | met | hold met at all corners |

Timing-annotated gate-level simulation (SDF, `make test-gl SDF=... CLK_NS=...`)
passes at the slow corner at 50 MHz, typical at 60 MHz and fast (hold) at
50 MHz.

## Verification

| Check | Target | What it covers |
|---|---|---|
| Golden model | `make test-model` | the ISS against the requirements, protocol tests with bus models and spec checkers |
| Shadow lockstep | `make test-shadow` | every model test again with the RTL SoC compared to the ISS every cycle |
| Harness self-tests | `make test-rtl2` | random whole-ISA lockstep, full chip over SPI, memory units |
| Formal | `make formal-v2` | SymbiYosys proofs and covers for timer, pins, lane, core, host link, SoC, FIFOs |
| Mutants | `make mutate-v2`, `make mutate-chip` | RTL bugs the proofs and the chip bench must catch |
| Pad-level performance | `make test-perf` | gate 5 PERF requirements on the full chip |
| Pins | `make test-pins` / `make test-gl` | the same pin tests on the RTL and the post-route netlist: host link, UART TX/RX, SPI controller (modes 0 and 3), I2C controller and target on one open-drain bus with clock stretching |

## Repo map

```
src/v2/                  SystemVerilog: Tiny Tapeout top, tk2_chip, SoC, core,
                         lanes, timer, pins, FIFOs, host link, memories
sw/tick/                 Python package `tick`: ISA, assembler, ISS (iss2, lane2),
                         config map (cfg2), host library (host2), tickctl
sw/programs/v2/          example programs (UART, SPI, I2C)
sw/host/                 RP2350 bridge and host README
verification/model2/     pytest: golden-model tests by requirement
verification/bus/        bus models and protocol checkers
verification/rtl2/       RTL benches, shadow lockstep, random lockstep
verification/formal2/    SymbiYosys proofs, covers and mutants
verification/perf2/      gate 5 pad-level performance tests
verification/gl2/        pin-level tests (RTL and gate level, optional SDF)
verification/hostlib/    host library tests against the model and the RTL
scripts/                 ISA table generator, v2 synthesis + STA
docs/                    info.md (datasheet), isa.md (ISA), v2/ (gate reports)
```

The retired v1 design (single context, `tick_v1_top`) is no longer in this
repository; it remains in the git history before the v2 restructure.

## Building the chip

Pushing triggers `.github/workflows/gds.yaml` (`tt-gds-action`,
`ihp-sg13cmos5l`). Tiles: **8×4** (`info.yaml`). Top module:
`tt_um_larsnitschke_tick`.

## AI assistance

I built Tick alone, with limited hardware experience, and it would not have
been possible without AI assistants. The competition allows this. v1 was
implemented with Cursor; for v2, Claude wrote the RTL, the tests and the
documentation from a specification we worked out together. All design
decisions and commits are mine.

The AI produced plausible code quickly, but independent checks kept finding
real problems: a random test that never ran the hardware, a formal proof
that never left reset, tests weakened until they passed, a synchroniser
that loaded the raw pin into every stage, a simulation race reported as a
speed, and confident timing predictions that were wrong. The golden model,
cycle-exact lockstep comparison, formal proofs and gate-level simulation are
what turned that into a working design. Treat the test and formal results
above as ground truth.

## License

Apache-2.0 — see [LICENSE](LICENSE).
