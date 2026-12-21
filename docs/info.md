## How it works

**Tick v2** is a programmable protocol emulator: two small processors (threads)
that make pins do UART, SPI, I2C and similar serial protocols with
cycle-exact timing, loaded and fed by a host over SPI. Built for the Jane
Street × Tiny Tapeout competition (IHP sg13cmos5l, 8x4 tiles).

- **Two threads, one datapath.** Thread 0 executes in even cycles, thread 1 in
  odd cycles. Each has a PC, four registers and flags; they share 128 words of
  instruction memory and 64 bytes of data memory. 16-bit instructions
  (`SET[.T]`, `IN[.T]`, `XFER`, `WAIT`, `PUSH`, `PULL`, `JMP`, `LDI`, ALU,
  `LDM`/`STM`, `MFS`/`MTS`): see [isa.md](isa.md).
- **A lane per thread** does the timing. A timer with a fractional period
  produces ticks; timed operations (`SET.T`, `IN.T`, each `XFER` bit) wait in a
  queue and act exactly on their tick, so pin edges stay on the grid while the
  program runs ahead. A bit engine shifts serial data, optionally with its own
  protocol clock (CPOL/CPHA) or following an external one (I2C clock
  stretching). Four event selectors per lane (levels, edges, host data) wake
  the thread or trap it. If the program falls behind, `MISS` is raised and a
  per-thread policy applies (flag, trap, send a default byte, stretch).
- **Pins.** Each thread owns four logical pins, mapped to any of the eight
  `uio` pads, each input, push-pull or open-drain, with an idle level. Inputs
  pass a 2-flop synchroniser (optional glitch filter); a pad change reaches the
  program 2 cycles later, an output change reaches the pad 1 cycle after its
  tick.
- **Host link.** SPI mode 0 on `ui[0..2]` / `uo[0]`, SCLK up to f_clk/8. The
  host writes the program and the per-thread configuration, starts and stops
  the threads, and exchanges bytes with each thread through two 8-deep FIFOs
  per thread (host to thread with LAST/CMD flags, thread to host with a 2-bit
  tag: data, end of frame, error, event).

Example programs in `sw/programs/v2`: UART TX and RX, SPI controller, target
and bus monitor, SPI target with command-dependent replies, I2C controller
(with arbitration and clock stretching), target (a small EEPROM in data
memory) and monitor.

### Performance (measured on the RTL at its pins, f_clk = 50 MHz)

| Protocol | Rate |
|---|---|
| SPI controller | SCLK f/4 (12.5 MHz) all modes; reads at f/4 with sample delay |
| SPI target | SCLK f/10, f/8 with 10 ns setup; reply bit 7 on MISO 3 cycles after CS falls |
| I2C target / controller | 400 kHz without stretching, 1 MHz with stretching |
| UART | full duplex up to f/16 (3.1 Mbaud) in 8-byte bursts; 2 Mbaud sustained both ways through the host link |
| Host link | ≈ 600 kB/s pushes, ≈ 300 k entries/s pulls at SCLK f/10 |

### Timing

Post-route signoff STA (IHP sg13cmos5l, 8x4 tiles): at 50 MHz, setup slack
+2.68 ns at the slow corner (1.08 V, 125 °C), +8.98 ns typical, hold met at all
corners. Fmax at the slow corner ≈ 57.7 MHz; at the board's 60 MHz the typical
corner has +5.6 ns. DRC (KLayout, PDK deck) and LVS clean, Tiny Tapeout
precheck green.

## How to test

Set the project clock to 50 MHz (60 MHz works at room temperature) and reset
the chip. All pads come up as inputs, both threads stopped.

With the Tiny Tapeout demo board (RP2350, stock MicroPython), from the repo:

```bash
pip install pyserial mpremote
mpremote cp sw/host/rp2350/tick_bridge.py :
cd sw
python -m tick.tickctl --port /dev/ttyACM0 info
# UART loopback: jumper uio0 -> uio4
python -m tick.tickctl --port /dev/ttyACM0 load uart_tx uart_rx -p baud=115200 \
    --send '0:hello\n' --recv 1 --wait 0.2
```

`info` reads STATUS and the ID register (0x39). The UART example sends
"hello" on `uio0` (thread 0) and receives it on `uio4` (thread 1). See
`sw/host/README.md` for the SPI and I2C examples and the Python API
(`tick.host2`). Without hardware, `tickctl --sim` runs the same commands on the
golden model.

Simulation: `make test-v2` in the repo (lint, RTL tests against the golden
model, formal proofs, pad-level performance tests); `make test-gl` runs the
pin-level tests on the gate-level netlist.

## External hardware

A host that speaks SPI mode 0 on `ui[0]` SCLK, `ui[1]` MOSI, `ui[2]` CS_n and
`uo[0]` MISO: the RP2350 on the demo board (bit-banged, `tick_bridge.py`) or
any microcontroller. The protocol peers (UART adapter, SPI or I2C devices,
another controller) go on the `uio` pads; I2C needs external pull-ups.
`uo[1..7]` show IRQ, RUN, ERR and each thread's MISS and TICK for a scope or
LEDs.
