"""machine.Pin stand-ins for the board bridge (sw/host/rp2350/tick_bridge.py).

``chip_pins(bench, cycles_per_op)`` gives a Pin class wired to the chip's
host-link pins in a ChipBench: writing SCLK/MOSI/CS_n sets ui[0..2] and lets
``cycles_per_op`` chip clocks pass (a pin call on the RP2350 takes time too);
reading MISO returns uo[0]. GPIO numbers as on the RP2350 demo board.

``EchoDevice`` is a pin-level SPI device for MicroPython-only checks: STATUS
0x01 during the first byte, then each byte it received, one byte late.
"""

GPIO_SCLK, GPIO_MOSI, GPIO_CS, GPIO_MISO = 17, 18, 19, 33
UI_BIT = {GPIO_SCLK: 0, GPIO_MOSI: 1, GPIO_CS: 2}


def chip_pins(bench, cycles_per_op=3):
    class Pin:
        OUT, IN = 1, 0

        def __init__(self, gpio, mode=0, value=None):
            self.gpio = gpio
            if value is not None:
                self.value(value)

        def value(self, v=None):
            if v is None:
                assert self.gpio == GPIO_MISO
                return bench.rtl.outputs()["uo_out"] & 1
            bit = UI_BIT[self.gpio]
            bench.ui = (bench.ui & ~(1 << bit)) | ((v & 1) << bit)
            bench.idle(cycles_per_op)
            return None

    return Pin


class EchoDevice:
    def __init__(self):
        self.lv = {GPIO_SCLK: 0, GPIO_MOSI: 0, GPIO_CS: 1}
        self.rx = []
        self._in = 0
        self._n = 0
        self._out = 0x01
        self._k = 0

    def pin_class(self):
        dev = self

        class Pin:
            OUT, IN = 1, 0

            def __init__(self, gpio, mode=0, value=None):
                self.gpio = gpio
                if value is not None:
                    self.value(value)

            def value(self, v=None):
                if v is None:
                    return (dev._out >> (7 - dev._k)) & 1
                dev.set(self.gpio, v)
                return None

        return Pin

    def set(self, gpio, v):
        old = self.lv[gpio]
        self.lv[gpio] = v
        if gpio == GPIO_CS and old == 1 and v == 0:
            self._out, self._k, self._n, self._in = 0x01, 0, 0, 0
        elif gpio == GPIO_SCLK and old == 0 and v == 1 and self.lv[GPIO_CS] == 0:
            self._in = (self._in << 1) | self.lv[GPIO_MOSI]
            self._n += 1
            self._k += 1
            if self._n == 8:
                self.rx.append(self._in)
                self._out, self._in, self._n, self._k = self._in, 0, 0, 0
