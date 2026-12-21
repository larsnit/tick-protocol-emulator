# Gate 5 report: demos and performance at the pads (Tick v2)

Requirements 0.2.9, §12.3 gate 5: PERF-02…09, plus PERF-10…13, which are
measured the same way. All benches and tests written by Claude. Commits are
local on branch `g5`, not pushed.

## How it is measured

PERF numbers are "measured at the pads" (§11). The G0-5 protocol tests already
measured them on the ISS, and `make test-shadow` reran them with the RTL SoC as
a shadow. Gate 5 measures them on the **full chip as a black box**:

| | G0-5 / shadow | Gate 5 (`verification/perf2`) |
|---|---|---|
| Chip | ISS (RTL SoC shadowed) | `tk2_chip` RTL, the same top that was hardened in gate 4 |
| Pads the bus models see | ISS `pad_out` / `pad_oe` | the RTL's `uio_out` / `uio_oe`; the models drive `uio_in` |
| Host | direct FIFO calls, one byte per cycle | the SPI host link at SCLK = f_clk/8 (HL-01 maximum): IMEM, configuration, DMEM, ENABLE, RUN and every FIFO byte |
| Reference | – | the ISS in lockstep, whole chip state, pins and STATUS byte compared every cycle; every transaction checked at SPI level against what the RTL decoded |

`verification/perf2/padchip.py` (`PadChip`) wraps the gate 3 full-chip bench
(`rtl2.shadow.chip.ChipBench`) so that it looks like the ISS chip to the bus
harness, and adds a non-blocking SPI host engine (one clock per step, so the
bus models keep running while a transaction is on the wire). The engine pushes
what the host has queued, up to the free FIFO space, and pulls what the chip
has. It knows each FIFO's fill level when it decides, as a host that read
TX_FREE / RX_COUNT would; it never overflows a FIFO. As a real host does, the
benches fill a FIFO before RUN with what the device needs first (bytes to send,
replies to give); the rest streams over the link.

Every external edge has a random phase against `clk` (the G0-5 models), with
fixed seeds.

## Results

`make test-perf`: **223 passed** (14 min 44 s).

| Requirement | Test file | Tests | Result |
|---|---|---|---|
| PERF-02 SPI controller: writes at f/4 in all 4 modes; reads at f/4 with `SMP_DLY` 3 and 4 (t_CO = 1 cycle target); reads at f/10 without | `test_perf_spi.py` | 48 | pass; SCLK half period exactly 2 cycles at the pad |
| PERF-03 SPI target ≤ f/10, random phase; f/8 with 10 ns setup; two transactions with underrun | `test_perf_spi.py` | 27 | pass; MISO never changes around a sampling edge (VER-06) |
| PERF-04 SPI target reply bit 7 at CS fall + 3 (mode 0) | `test_perf_spi.py` | 8 seeds | pass: the RTL pad drives bit 7 from exactly M+3 in all 8 |
| PERF-13 command-dependent reply, no pre-queue, f/22 | `test_perf_spi.py` | 3 | pass (64-byte table loaded over the link) |
| SPI monitor (both threads, no pin driven) | `test_perf_spi.py` | 12 | pass |
| PERF-05 I2C target 400 kHz without stretching, 1 MHz; never pulls SCL while high | `test_perf_i2c.py` | 9 | pass; DMEM loaded and read back over the link |
| PERF-11 I2C controller with `CLK_FOLLOW`, stretching target (0, 40, 150 cycles), 300 ns rise | `test_perf_i2c.py` | 12 | pass |
| PERF-12 SDA ≥ `DRV_DLY` after SCL falls and before a stretch release | `test_perf_i2c.py` | 9 | pass |
| I2C arbitration loss and recovery, NACK handling, monitor, v1 regressions A12/A13 | `test_perf_i2c.py` | 30 | pass |
| PERF-06 on the chip: f/16 full duplex, bursts of FIFO_DEPTH (8) each way, senders ±3 % | `test_perf_uart.py` | 15 | pass; TX frames back to back (gap 160 ± 1 cycles), every bit edge within 1 cycle |
| PERF-06 through the link: 2 Mbaud (f/25) sustained, 40 bytes each way, TX alone, RX alone, full duplex | `test_perf_uart.py` | 9 | pass; TX gap 250 ± 1 cycles for all 40 frames, nothing lost in RX |
| PERF-10 RX samples within ±1 cycle of the nominal grid, PER 12 / 13 / 16, senders ±3 % | `test_perf_uart.py` | 18 | pass |
| PERF-07 SET.T stream at PER = 3 on both threads at once | `test_perf_core.py` | 3 | pass; both pads toggle every 3 cycles, no MISS |
| PERF-08 wake (CON-08) at the pads, either thread waiting, other thread busy | `test_perf_core.py` | 12 | pass: pad response at M+5 or M+6 (by slot parity); bound M+6 |
| PERF-08 trap (CON-09) at the pads | `test_perf_core.py` | 6 | pass: pins idle at the pad at exactly M+4; handler's SET at the pad by M+8 |
| PERF-09 host-link throughput (spec v0.2: ≈ 600 kB/s push, ≈ 300 k entries/s pull at SCLK f/10) | `test_perf_link.py` | 2 | **614 kB/s and 307 k entries/s** at f/10; 767 kB/s and 384 k entries/s at f/8 |

How the PERF-08 bounds read at the pads (L_IN = 2, L_OUT = 1): an edge first
at the input pad in cycle M is visible in v = M + 2. CON-08 puts the waiting
thread's next X by v + 2; an untimed SET acts in its acceptance cycle, X + 1
(CON-02), and reaches the pad at X + 2 (CON-04), so the pad answers by M + 6.
CON-09 puts the idle drive at action cycle v + 1 (pad M + 4) and the
handler's first X by v + 4 (its SET at the pad by M + 8).

### What PERF-06 means through the link

A 2-byte PUSH takes about 140 cycles at SCLK = f_clk/8, an 8-byte PUSH about
590, and a PULL about 2 bytes on the wire per entry. So the link carries
2 Mbaud (250 cycles per frame) both ways at once, but not f/16 (160 cycles
per frame) both ways: at f/16 the chip runs bursts of FIFO_DEPTH, exactly as
PERF-06 says. The tests check both halves separately. The first frames of a
stream should be preloaded before RUN (the host-software report saw a 34-cycle
gap after frame 1 when the stream starts with a 1-byte PUSH).

## Zero-delay simulation and timing at the pads

§11 says no performance number may come from zero-delay simulation alone.
The cycle numbers above hold for the hardened chip because:

* every pad input goes through the 2-flop synchroniser (CON-05), so the
  random phase of the external edges covers every arrival time within a cycle;
* every pad output comes from a flip-flop through the pin mux, and gate 4's
  signoff STA constrains both: `IO_DELAY_CONSTRAINT` = 20 % (4 ns in, 4 ns out
  at 50 MHz) is part of the +2.68 ns slow-corner slack;
* the routed netlist ran the pin-level UART, IMEM/DMEM and STATUS tests in
  gate 4 (VER-07, `make test-gl`), 3/3 pass.

* the same pin-level tests also ran on the routed netlist **with the signoff
  delays** (SDF from gate 4's STA, `make -C verification/gl2 GATES=yes
  SDF=<file> CLK_NS=<period>`): status/ID/reset, CFG/IMEM/DMEM round trip
  over SPI at f/8, and UART TX and RX programs.

| Corner (SDF) | Clock | Checks | Result |
|---|---|---|---|
| slow 1.08 V 125 °C | 50 MHz (20 ns) | setup at the PERF-01 corner | 3/3 pass |
| typical 1.20 V 25 °C | 60 MHz (16.666 ns) | the board clock | 3/3 pass |
| fast 1.32 V -40 °C | 50 MHz | hold (shortest delays, real clock tree) | 3/3 pass |
| slow, as a control | 166 MHz (6 ns) | the delays are really applied | fails, as it must |

Icarus 12 applies the SDF cell delays (IOPATH, computed by STA from the
real loads and slews) but not the INTERCONNECT wire delays; those are at most
0.19 ns at the slow corner (mean 0.003 ns), well inside the 2.68 ns of slack.
The cells' `$setuphold` checks are not evaluated (Icarus does not support
them), so a violation would show as wrong data, which the tests check.

## Requirements 0.2.9

Lars accepted G4-Q1..Q3. Requirements draft 0.2.9 (outside the repo, next to
this report) says, with no behaviour change:

* FIFO-04: SOFT_RESET clears the FIFOs and nothing else. The old v1 table in
  `docs/isa.md` that said otherwise is removed.
* new SYS-09: RUN = 0 freezes the core and both lanes, keeps the lanes' OE
  state, and still takes enable edges.
* CORE-12: an accepted enable edge clears the thread's sticky error bits; a
  rejected one clears nothing and sets `ERR.CFG`.
* SYS-02 / IMEM-06: the IMEM is flip-flops since gate 4; no latch exception.

New ISS test `test_FIFO04_soft_reset_keeps_thread_and_CORE12_clears_sticky`
(model2: 441 pass). The setup-order test of gate 4 already covers SYS-09's
pin side and the pause/resume.

## Not done here

* The GitHub Actions results of the pushed gate 4 commit (GDS, precheck, GL
  test): this session has no GitHub API access.
* Demos on the board: the host library and RP2350 bridge are on branch
  `g5-host` (separate report); running them on hardware needs the chip.
