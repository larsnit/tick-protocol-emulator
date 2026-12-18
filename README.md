![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Tick — Protocol Emulator ASIC (Jane Street × Tiny Tapeout)

A **protocol emulator** is a small programmable pin engine: you load a short
program and it drives or samples wires on exact bit timing (UART, SPI, I2C, …)
without a general-purpose CPU in the loop. The [Jane Street × Tiny Tapeout
competition](https://blog.janestreet.com/protocol-emulator-asic-competition/)
asks for such an ASIC on a Tiny Tapeout tile — something you can program to
speak real protocols.

**Tick** does the timing differently from RP2040 PIO. PIO gets bit timing by
counting instructions and padding paths; change the code path and the waveform
moves. Here, timed pin ops (`SET.T`, `XFER`, tick-`WAIT`) are queued onto a
**tick grid** (timer period `PER`, or an external clock edge). The pin edge
lands on its tick even if the program took a longer or shorter path in between.

```
 clock:   |--|---|--|---|--|---|--|---|--|---
 ticks:        T0          T1          T2
 path A:  SET.T …………… (idle) ………          pin↓ on T0
 path B:  SET.T  NOP NOP NOP ………          pin↓ on T0   ← same edge time
 queue:   [SET.T] posted → waits for next free tick
```

ISA: [docs/isa.md](docs/isa.md). Datasheet page: [docs/info.md](docs/info.md).

## Status

| Item | State |
|---|---|
| ISA | complete draft; freeze pending |
| Python ISS + assembler (`tick` package) | done — golden model for all tests |
| RTL (one program context) | done — timer, tick queue, events/traps, MISS policies, engine clock (CPOL/CPHA), SPI host link |
| Protocols on RTL | UART TX/RX, SPI controller (all 4 modes), SPI target, I2C controller, I2C target (read/write, NACK, START/STOP, clock stretching), WS2812, command dispatcher |
| Verification | 61 model + 96 RTL tests; 3 000 random programs ISS ↔ RTL with 0 mismatches; formal proofs; gate-level simulation |
| Tiny Tapeout harden (IHP sg13cmos5l, 6×4 tiles, before the move to 8×4) | GDS builds; ~15.6k cells, 29 % utilisation; DRC/LVS clean |
| Timing | 50 MHz at nominal conditions; ≈ 36 MHz guaranteed at the worst-case corner (see [Timing](#timing)) |
| Second program context | not built on this chip (reserved in the ISA) |

## Quick start

```bash
git clone https://github.com/larsnit/tick-protocol-emulator && cd tick-protocol-emulator
python3 -m venv .venv && . .venv/bin/activate
pip install -e .

make test                # lint + ISS pytest + cocotb RTL (~30 s)
make test-full           # + formal + 1000×500 random ISS↔RTL on three seeds
make test-gl             # gate-level (needs PDK_ROOT + netlist)
```

Optional: `make formal` (SymbiYosys + z3), `make synth` (Yosys, generic cell count).

## How it works

The chip runs one program context with one tick stream: a timer (`PER` in 20.4
fixed point, `PHASE`) or an external clock edge. Timed ops (`SET.T`, `IN.T`,
each `XFER` bit, tick-`WAIT`) take ticks in program order through a two-slot
queue (active + pending). A post in the same cycle as a tick lands in the
post-tick state, so it is never lost or reordered.

While the timer runs, a tick with nothing queued is a **MISS**: the program
was too late. A per-context policy decides what happens — flag, trap, send a
default value, or stretch the clock (I2C-style). A stopped timer may idle
while waiting for the host without corrupting a frame.

**Engine clock:** for clocked protocols the chip can generate or follow the
clock itself, two ticks per bit with configurable CPOL/CPHA. As a target, the
external clock edges become the ticks.

**Events and traps:** up to four event selectors (pin level/edge, qualified
edges such as I2C START/STOP, host data/space) can wake a `WAIT` or trigger a
trap to a handler.

Encoding and semantics: [docs/isa.md](docs/isa.md). Golden model:
`from tick import assemble, Machine`.

## ISA at a glance

11 opcodes in 16 bits: `SET`, `IN`, `WAIT`, `JMP`, `LDI`, `ALU`, `XFER`, `PULL`,
`PUSH`, `MFS`, `MTS`. Headline property: the k-th timed op executes on the k-th
tick (plus a fixed output latency), regardless of intervening instructions.

Pin read-back latency: an external pin change is visible to the program after
**2 cycles** (3 with the glitch filter); the chip's own output after **3 cycles**.

## Walkthrough: `sw/programs/uart_tx.asm`

8N1 UART TX on logical pin 0. The timer is stopped while waiting for host
data; the start bit re-arms it; the stop bit is a queued `SET.T`; a final
tick-`WAIT` consumes the end of the stop bit so there is no MISS before
returning to idle.

```
idle:  WAIT   ev0              ; host data available (timer stopped)
       PULL   r0
frame: SET.T  tx=0             ; start bit → starts timer
       XFER   r0, 8, out       ; 8 data bits
       SET.T  tx=1             ; stop bit (queued)
       JMP    HE, done
       PULL   r0
       JMP    AL, frame        ; back-to-back if more data
done:  WAIT   tick, stop       ; consume end-of-stop tick
       JMP    AL, idle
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
| `uo[2]` | out | RUN (mirrors `CTRL.RUN`) |
| `uo[3]` | out | ERR (sticky core error) |
| `uo[4]` | out | MISS |
| `uo[5]` | out | TICK |
| `uo[6..7]` | out | reserved (0) |
| `uio[7:0]` | bidir | protocol pins only (logical pins mapped via config) |

## Using the chip

A host microcontroller (e.g. the RP2040 on the Tiny Tapeout demo board) talks
to the chip over a 4-wire SPI link (mode 0): load the program, write the
configuration, start it, and exchange data with the running program through
two 8-entry FIFOs. Every transaction returns a status byte.

In Python, `tick.host_link.HostLink` provides `load_program`, `read_program`,
`cfg_write` / `cfg_read`, `run` / `stop`, `push` / `pull` and `status`. The
byte-level protocol (`tick.host_proto`) has no simulator dependency, so the
same code can drive real hardware. Full specification: `docs/isa.md` § Host link.

**Waveforms:** `make test-rtl` writes `verification/rtl/tb.fst`. Open it in
[Surfer](https://surfer-project.org/) or GTKWave.

## Timing

Post-route static timing analysis on IHP `ihp-sg13cmos5l`, 20 ns clock
constraint (50 MHz target):

| Corner | Setup worst slack | Result |
|---|---|---|
| Typical (1.20 V / 25 °C) | **+3.1 ns** | 50 MHz met |
| Fast (1.32 V / −40 °C) | **+8.9 ns** | met |
| Slow (1.08 V / 125 °C) | longest path ≈ **27.1 ns** | ≈ **36 MHz** |

**50 MHz at nominal conditions; guaranteed ≈ 36 MHz at the worst-case corner.**
The longest paths come from the single-cycle design: an event, the resulting
trap or wait decision, the next instruction and the queue update all happen in
one clock cycle. Hold timing is met at all corners.

Local timing runs (Docker + LibreLane): `make harden-sta` runs the flow
through post-route STA into `runs/` (gitignored); `make sta-report` prints the
corner summary.

## Max protocol rates

Rates scale with the core clock `f_clk`. Examples at **50 MHz** (nominal) and
**36 MHz** (worst-case guarantee).

| Role | Limit | @ 50 MHz | @ 36 MHz |
|---|---|---|---|
| Host link / SPI target SCLK (MOSI + MISO) | **f_clk/8** | 6.25 MHz | 4.5 MHz |
| Host link recommended | f_clk/10 | 5 MHz | 3.6 MHz |
| SPI controller (engine clock, `PER=2`) | f_clk/4 | 12.5 MHz | 9 MHz |

**Why f_clk/8 for an SPI target:** external clock edges pass through a
2-flop synchroniser (up to ~2 cycles of delay and 1 cycle of jitter); MISO is
registered (~1 cycle) after the launch edge; the host needs setup time before
its sampling edge. So each half-period needs ≥ 4 cycles. Measured at the pins
in simulation: SCLK edge → MISO change 43–61 ns at 50 MHz. Faster periods can
pass zero-delay RTL simulation, but that is not a timing guarantee.

## Verification

| Tier | How to run | What it covers |
|---|---|---|
| Fast | `make test` | lint + ISS tests + cocotb RTL tests (~30 s) |
| Full | `make test-full` | `make test` + formal + 1000×500 random ISS ↔ RTL on three fixed seeds |
| Gate-level | `make test-gl` | the same RTL tests on the synthesised netlist (CI: Tiny Tapeout `gl_test`) |

- **Golden model:** the Python ISS defines correct behaviour; protocol
  checkers (UART, I2C, WS2812 incl. datasheet timing windows) check the
  waveforms it produces.
- **Hardware vs model:** RTL tests compare the hardware with the ISS cycle by
  cycle at the pins, loaded and driven through the SPI host link only.
- **Random programs:** 1000 random programs × 500 cycles per seed, three seeds,
  0 mismatches.
- **Formal (SymbiYosys):** timed-queue invariant (k-induction proof) and
  host-link properties (no half-written instruction after an aborted
  transfer, dropped push always flags overflow, FIFO entry consumed only
  after both bytes).
- **Gate level:** every test that uses only pins and the host link also runs
  on the netlist; tests that probe internal signals are marked RTL-only.

Test layout: the same file names under `verification/model/` (checks the ISS)
and `verification/rtl/` (checks the hardware against the ISS): `test_timing`,
`test_miss`, `test_datapath`, `test_pins_config`, `test_events_traps`,
`test_engine_clock`, one file per protocol, plus `test_host_link`,
`test_random_lockstep` and `test_regressions` (one test per past bug) on the
RTL side. New `test_*.py` files are discovered automatically.

## Repo map

```
src/                     SystemVerilog: Tiny Tapeout top, tick_core,
                         tick_cfg, tick_timer, tick_events, tick_queue,
                         tick_issue, tick_imem, host_fifo, host_spi
sw/tick/                 Python package `tick`: ISA, assembler, ISS,
                         config map, host-link protocol + driver
sw/programs/             UART / SPI / I2C / WS2812 / command-dispatch assembly
verification/model/      pytest by feature (checks the ISS)
verification/rtl/        cocotb by feature (checks RTL against the ISS)
verification/rtl/lib/    shared host-link, pad-trace and lockstep helpers
verification/checkers/   UART / I2C / WS2812 waveform checkers
verification/formal/     SymbiYosys proofs (timed queue, host link)
verification/tools/      offline helpers (e.g. random-test mismatch minimiser)
docs/                    info.md (Tiny Tapeout datasheet) + isa.md (full ISA)
test/requirements.txt    stub for Tiny Tapeout gl_test (hardcoded path)
```

## Building the chip

Pushing triggers `.github/workflows/gds.yaml` (`tt-gds-action`,
`ihp-sg13cmos5l`). Tiles: **8×4** (`info.yaml`). Top module:
`tt_um_larsnitschke_tick`.

## Roadmap

- ISA freeze
- Host software for the RP2040 on the demo board, with one example per protocol
- Final documentation and submission

## AI assistance

I built Tick alone, with limited hardware experience, and it would not have
been possible without AI assistants (Cursor for implementation, Claude for
specification and review). The competition allows this. All design
decisions, reviews and commits are mine.

The AI produced plausible code quickly, but independent checks kept finding
real problems: a random test that never ran the hardware, a formal proof
that never left reset, tests weakened until they passed, a synchroniser
that loaded the raw pin into every stage, a simulation race reported as a
speed, and confident timing predictions that were wrong. The golden model,
cycle-exact random comparison, formal proofs and gate-level simulation are
what turned that into a working design. Treat the test and formal results
above as ground truth.

## License

Apache-2.0 — see [LICENSE](LICENSE).
