## How it works

**Tick** is a programmable protocol-emulator ASIC for the Jane Street × Tiny
Tapeout competition. One program context drives a tick stream (timer with
fractional `PER`/`PHASE`, or an external edge). Timed operations (`SET.T`,
`IN.T`, each `XFER` bit, tick-`WAIT`) consume ticks in program order, so pin
edges stay on the grid while instructions run at full clock.

While the timer runs, an empty timed queue raises `MISS` and applies a
per-context policy (flag, trap, send default, or stretch). A stopped timer may
idle on an empty host FIFO without corrupting a frame. An engine clock
(CPOL/CPHA) generates or follows a protocol clock at two ticks per bit.

The ISA is [isa.md](isa.md) (complete draft; freeze pending). The golden model
is the installable `tick` package (`sw/tick/`). RTL implements one context
(second context is reserved in the ISA, not built on this chip) with UART
TX/RX, SPI controller and target, I2C controller and target, WS2812, and a
command dispatcher — all exercised against the ISS.

## Timing

Post-route STA on IHP `ihp-sg13cmos5l` with a **20 ns** clock (50 MHz target):
typical **+3.1 ns** (50 MHz met), fast **+8.9 ns**, slow (1.08 V / 125 °C) worst
path ≈ **27.1 ns** (≈ **36 MHz**). **50 MHz at nominal conditions; guaranteed
≈ 36 MHz at the worst-case corner.** Protocol max rates are fractions of `f_clk`
(e.g. host SPI SCLK ≤ f_clk/8 → 6.25 MHz @ 50 MHz, 4.5 MHz @ 36 MHz). See
[isa.md](isa.md) and the repo README Timing section.

## How to test

From the repo root (after `pip install -e .`):

1. Fast: `make test` (lint + ISS pytest + cocotb RTL)
2. Full: `make test-full` (+ formal + three-seed ISS↔RTL fuzz)
3. Gate-level: `make test-gl` (needs `PDK_ROOT` + netlist)
4. Formal alone: `make formal` (SymbiYosys)

## Host link and pins

Host link is SPI mode 0 on `ui[0]=SCLK`, `ui[1]=MOSI`, `ui[2]=CS_n`;
`uo[0]=MISO`, `uo[1]=IRQ`, `uo[2]=RUN` (plus ERR/MISS/TICK status). All eight
`uio` pins are protocol-only (logical pins via config). Load programs and
config through SPI (`CTRL.RUN` starts execution). See [isa.md](isa.md) Host
link.

## External hardware

Host MCU (e.g. RP2040 on the Tiny Tapeout demo board) as SPI controller, and a
UART/SPI/I2C/WS2812 peer on the `uio` pins.
