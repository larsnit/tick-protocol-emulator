# Tick v2 host software

Programs the Tick v2 chip over its SPI host link (ui[0] SCLK, ui[1] MOSI,
ui[2] CS_n, uo[0] MISO) from a PC through the RP2350 on the Tiny Tapeout demo
board, or from the board alone.

| File | Runs on | What |
|---|---|---|
| `sw/tick/host2.py` | PC and MicroPython | Host library: every host-link command, registers, flow-controlled send/receive, `load` (program + configuration + start). No dependencies. |
| `sw/tick/program2.py` | PC | Builds IMEM words + configuration bytes from `.asm` files with `;@` config headers (the examples in `sw/programs/v2`). |
| `sw/tick/host2_serial.py` | PC | Transport: USB serial to the board bridge (needs `pip install pyserial`). |
| `sw/tick/host2_model.py` | PC | Transport: the ISS, no hardware (`tickctl --sim`). |
| `sw/tick/tickctl.py` | PC | Command-line tool. |
| `sw/host/rp2350/tick_bridge.py` | RP2350 (MicroPython) | Bit-banged SPI on the four pins + a one-line-per-transaction serial protocol. |

The bridge is deliberately dumb: all encoding and checking happens in
`host2.py`, which is tested against the full-chip RTL and the model
(`verification/hostlib`, 48 tests).

## Setup (demo board with the stock TT MicroPython firmware)

```bash
pip install pyserial mpremote
mpremote cp sw/host/rp2350/tick_bridge.py :      # once
cd sw
python -m tick.tickctl --port /dev/ttyACM0 info  # COMx on Windows
```

`tickctl` starts the bridge through the board's REPL, selects the project
(`--project`, default `tt_um_larsnitschke_tick`), sets the project clock
(`--clock`, default 50 MHz) and pulses reset (`--no-reset` to skip). The same
`--clock` value goes into the program headers' timing (`f`), so baud rates and
bit periods match the real clock.

## Use

```bash
# UART: TX on thread 0 (uio0), RX on thread 1 (uio4); jumper uio0 -> uio4 to loop back
python -m tick.tickctl --port /dev/ttyACM0 load uart_tx uart_rx -p baud=115200 \
    --send '0:hello\n' --recv 1 --wait 0.2
python -m tick.tickctl --port /dev/ttyACM0 io --send 0:x:48690a --recv 1
python -m tick.tickctl --port /dev/ttyACM0 dump        # registers, cfg (IMEM/DMEM when stopped)
python -m tick.tickctl --port /dev/ttyACM0 stop

# the same without hardware (the ISS; --loopback wires pad 0 to pad 4)
python -m tick.tickctl --sim --loopback 0:4 load uart_tx uart_rx -p baud=1e6 \
    --send '0:hello\n' --recv 1 --wait 0.0002

python -m tick.tickctl asm spi_controller -p per=5    # words + config bytes, no chip
```

From Python:

```python
from tick.host2 import TAG_EOF, TickHost
from tick.host2_serial import SerialTransport
from tick.program2 import build

h = TickHost(SerialTransport.open("/dev/ttyACM0", clock_hz=50e6))
p = build("spi_target", None, {"cpol": 0, "cpha": 0})
h.load(p.words, p.cfg_bytes(), enable=p.enable_mask(), preload={0: b"\x12\x34"})
print(h.recv_until(0, tag=TAG_EOF))   # bytes the controller sent, then EOF
```

On the board alone (copy `sw/tick/host2.py` to the board as `host2.py`):

```python
import host2, tick_bridge
h = host2.TickHost(tick_bridge.BitBangSpi())
h.probe()
```

## Rules the library follows (and you should too, if you drive the link yourself)

- **RUN before ENABLE.** A thread enabled while RUN = 0 does not drive its
  pins' idle levels when RUN later rises; its push-pull pins stay undriven
  until the program first sets them (seen on the RTL and the ISS alike).
  `TickHost.start()` and `load()` write RUN first.
- **Preload data a program needs at once** (an SPI target's first reply):
  `load(..., preload={t: bytes})` pushes it while the threads are still off.
- **IMEM/DMEM only while both threads are disabled** (else LINKERR.IMEM_REJECTED
  and reads return 0). `load()` halts first; `dump` reads IMEM/DMEM only when
  stopped.
- **Host speed.** A controller program (SPI, I2C) starts its bus transfer on
  the first byte and needs the next bytes in time. The bit-banged bridge moves
  a byte in tens of microseconds, slower than an SPI byte at f/10 or an I2C
  byte at 400 kHz, so on the board keep controller transfers short and expect
  them to work only if the program waits for the whole transfer (see the
  gate 5 report). UART TX is safe at any speed: it just leaves gaps.
- `SCLK` must stay below f_clk/8. Bit-banged MicroPython is far below that for
  a project clock of a few MHz or more; for slower clocks pass `--half-us`.

## Tests

```bash
python -m pytest verification/hostlib -q     # ~3 min; builds the RTL model with Verilator
```
