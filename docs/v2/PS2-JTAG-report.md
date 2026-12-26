# PS/2 and JTAG on Tick v2

Question: can the chip, as designed, do PS/2 and JTAG? Yes, both, in both roles,
as programs. No RTL was changed.

| Program | Role | Words (of 128) | Pins | Speed |
|---|---|---|---|---|
| `ps2_host.asm` | PC side: receives scan codes, sends commands | 72 | 2 | 10 to 16.7 kHz, the whole legal range |
| `ps2_device.asm` | keyboard / mouse side | 90 | 2 | makes a 12.5 kHz clock |
| `jtag_controller.asm` | debug probe | 52 | 4 | TCK up to f/4 (12.5 MHz at 50 MHz) |
| `jtag_target.asm` | JTAG device: full TAP, IDCODE, BYPASS, 8-bit USER register | 89 | 4 | TCK up to f/64 (781 kHz at 50 MHz) |

## What was tested

On the model (`verification/model2/test_proto_ps2.py`, `test_proto_jtag.py`) and
at the pads of the full-chip RTL with every host byte over SPI and the model in
lockstep (`verification/perf2/test_perf_ps2_jtag.py`). Bus models are written
from the protocol descriptions, not from the programs.

- PS/2 host: receive and send at 10, 12.5 and 16.7 kHz; bad parity, bad stop bit,
  device dying mid-frame, no device, no acknowledge.
- PS/2 device: send, receive, bad parity, PC cutting a frame short (resent),
  PC cutting in with a command.
- JTAG controller: IDCODE, IR and DR scans, BYPASS with 1 to 40 bits, two devices
  with different IR lengths in one chain; and the OpenCores `tap_top.v`
  (freecores/jtag, not in this repository; set `OPENCORES_TAP` to its
  `tap/rtl/verilog` directory to run that test).
- JTAG target: IDCODE, BYPASS, USER both ways, Pause-DR mid-shift, reset by five
  TMS = 1 clocks, TDO driven only in the shift states.
- Together: two PS/2 ports (one copy of the program on both threads); PS/2 host
  beside a JTAG controller (124 words).

PS/2 cases run with a 2 MHz chip clock to keep simulation short (fewer cycles per
bit than on the board); one case runs at 50 MHz, on the model only.

## Limits

- **JTAG target speed.** Works at a TCK half period of 32 cycles and fails at 28.
  The TAP state machine is software; the bit engine cannot help because TMS can
  end a shift at any bit and the engine drops an unfinished job on a trap.
- **JTAG controller throughput.** f/4 holds inside a burst already in the FIFO.
  Sustained, the host link is slower (8-entry FIFOs, three link bytes per full
  duplex byte); TCK then waits low, which JTAG allows. At f/4 TDO sampling needs
  `smp_dly` 2 to 4 with a 1-cycle clock-to-output device.
- **Pins.** A thread has four, so JTAG has no TRST or SRST unless the other thread
  drives them.
- **Program memory.** 128 words for both threads. The two PS/2 programs do not fit
  together (162), nor the two JTAG programs (141). Two PS/2 hosts fit only by
  sharing one copy; `tickctl` always loads two, so this needs the Python API.
- **`tickctl`** cannot send CMD entries, which `jtag_controller` needs; use
  `TickHost` from Python with the helpers in `sw/tick/jtag.py`.
- **Voltage.** PS/2 is a 5 V bus: use level shifters.
- Not tested on silicon or an FPGA, nor with the gate-level netlist.
