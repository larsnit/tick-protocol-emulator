"""Bus models and protocol checkers for the Tick v2 protocol tests (G0-5).

Written from the protocol specifications (UART 8N1, SPI modes 0-3, I2C-bus
UM10204), not from the ISS (VER-06, VER-10). The ISS is reached only through
``Chip.step(pad_in)``, ``Chip.pad_out`` / ``Chip.pad_oe`` and the host-link
calls ``host_push`` / ``host_pull`` (ISS-07).

Time: one clock cycle is 20 ns (f_clk = 50 MHz). External devices run on their
own continuous time base; ``phase`` (0 <= phase < 1 cycle, drawn from the test's
seed) shifts every external edge against the chip clock, so the tests see
random phase relative to ``clk`` (§11).

Modules:
  harness  Bench (per-cycle bus resolution, open drain, rise time), Host
  uart     UartSender (baud error, back-to-back frames, break), UartLine checker
  spi      SpiController / SpiTarget models (t_CO >= 1 cycle), MISO-stability checker
  i2c      I2cController / I2cTarget models (stretching, late ACK, NACK last byte,
           repeated START), "never pull SCL while high" checker
"""

T_CYCLE_NS = 20.0
