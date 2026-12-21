"""Host library for the Tick v2 chip over its SPI host link (HL-01/02).

Plain Python with no simulator dependency. The same file runs on CPython (the
PC) and on MicroPython (the RP2350 on the Tiny Tapeout demo board: copy it to
the board as ``host2.py``). So it uses no typing, dataclasses or f-string
format specs that MicroPython lacks.

The library only builds and parses transactions. A *transport* moves the
bytes: any callable, or any object with ``xfer``, that takes the bytes the
host sends in one transaction (CS_n low ... CS_n high) and returns the same
number of bytes read on MISO. Transports in this repository:

* ``tick.host2_serial.SerialTransport``: PC -> USB serial -> RP2350 bridge
  (``sw/host/rp2350/tick_bridge.py``) -> SPI pins;
* ``tick_bridge.BitBangSpi``: the SPI pins themselves, on the board;
* ``tick.host2_model.ModelTransport``: the ISS (no hardware);
* ``verification/hostlib``: the full-chip RTL simulation.

Command set and byte formats: docs/v2/G3-report.md (host-link table) and
requirements 0.2.8 HL-01..03, CFG-07/08.
"""

# -- commands (HL-02) ---------------------------------------------------------
CMD_NOP = 0x00
CMD_CFG_WRITE = 0x01
CMD_CFG_READ = 0x02
CMD_IMEM_WRITE = 0x03
CMD_IMEM_READ = 0x04
CMD_DMEM_WRITE = 0x05
CMD_DMEM_READ = 0x06
CMD_PUSH = 0x10          # | t << 2 | cmd << 1 | last
CMD_PULL = 0x20          # | t

# -- STATUS byte (HL-03) --------------------------------------------------------
ST_RUN = 0x80
ST_IRQ = 0x40
ST_RX_AVAIL = 0x20
ST_TX_FULL = 0x10
ST_ERR = 0x08
ST_LINKERR = 0x04
ST_MARK_MASK = 0x03
ST_MARK = 0x01           # bits 1:0 = 01 on a live chip

# -- shared registers (CFG-07) -------------------------------------------------------
REG_ENABLE = 0x00
REG_CTRL = 0x01
REG_TX_FREE = (0x02, 0x06)
REG_RX_COUNT = (0x03, 0x07)
REG_LINKERR = 0x04
REG_ID = 0x05

CTRL_RUN = 0x01
CTRL_SOFT_RESET = 0x02
CTRL_IRQ_EN_RX = 0x04
CTRL_IRQ_EN_ERR = 0x08
CTRL_IRQ_EN_RX_T = (0x10, 0x20)
CTRL_IRQ_MASK = 0x3C     # the bits that are kept when RUN / SOFT_RESET change

LINKERR_BADCMD = 0x01
LINKERR_OVERFLOW = 0x02
LINKERR_REJECTED = 0x04  # IMEM/DMEM access while a thread is enabled (IMEM_REJECTED)
LINKERR_ABORTED = 0x08
LINKERR_ALL = 0x0F

ID_V2 = 0x39             # CFG-08

# -- sizes ------------------------------------------------------------------------
N_THREADS = 2
IMEM_WORDS = 128
DMEM_BYTES = 64
FIFO_DEPTH = 8
THREAD_BASE = (0x10, 0x30)
THREAD_BYTES = 0x1E      # 0x1E..0x1F of each block are reserved (read 0)
CFG_BYTES = 0x50

TAG_DATA = 0
TAG_EOF = 1
TAG_ERR = 2
TAG_EVT = 3
TAG_NAMES = ("DATA", "EOF", "ERR", "EVT")


class TickError(Exception):
    pass


class NoChipError(TickError):
    """STATUS bits 1:0 are not 01: MISO is floating, stuck, or the chip is not
    selected / clocked / out of reset."""


class LinkError(TickError):
    """A LINKERR bit is set, or a read returned bytes no chip can send."""


class ConfigError(TickError):
    """The chip reports ERR after the configuration was applied."""


class FlowTimeout(TickError):
    pass


def _check_thread(t):
    if t not in (0, 1):
        raise ValueError("thread must be 0 or 1")


def _byte(v):
    if not 0 <= v <= 0xFF:
        raise ValueError("byte out of range: %r" % (v,))
    return v


# -- encoders: the bytes the host sends (pure functions) ---------------------------------------


def enc_nop():
    return bytes([CMD_NOP])


def enc_cfg_write(addr, data):
    return bytes([CMD_CFG_WRITE, _byte(addr)] + [_byte(d) for d in data])


def enc_cfg_read(addr, n):
    return bytes([CMD_CFG_READ, _byte(addr), 0] + [0] * n)


def enc_imem_write(waddr, words):
    out = [CMD_IMEM_WRITE, waddr]
    for w in words:
        if not 0 <= w <= 0xFFFF:
            raise ValueError("IMEM word out of range: %r" % (w,))
        out.append(w >> 8)
        out.append(w & 0xFF)
    return bytes(out)


def enc_imem_read(waddr, n):
    return bytes([CMD_IMEM_READ, waddr, 0] + [0] * (2 * n))


def enc_dmem_write(addr, data):
    return bytes([CMD_DMEM_WRITE, addr] + [_byte(d) for d in data])


def enc_dmem_read(addr, n):
    return bytes([CMD_DMEM_READ, addr, 0] + [0] * n)


def enc_push(t, data, cmd=False, last=False):
    _check_thread(t)
    return bytes([CMD_PUSH | (t << 2) | (2 if cmd else 0) | (1 if last else 0)]
                 + [_byte(d) for d in data])


def enc_pull(t, n):
    _check_thread(t)
    return bytes([CMD_PULL | t, 0] + [0] * (2 * n))


def _check_range(start, n, size, what):
    if n < 0 or start < 0 or start + n > size:
        raise ValueError("%s range %d..%d outside 0..%d" % (what, start, start + n - 1, size - 1))


def decode_pairs(rx):
    """PULL read data (the bytes after the dummy) -> [(tag, data)] of the valid
    pairs, in order. An empty slot (VALID = 0) consumed nothing, so a valid pair
    after it is still the next entry."""
    out = []
    for i in range(0, len(rx) - 1, 2):
        tag, data = rx[i], rx[i + 1]
        if tag & 0x80:
            if tag & 0x7C:
                raise LinkError("bad TAGBYTE 0x%02x" % tag)
            out.append((tag & 3, data))
        elif tag or data:
            raise LinkError("empty PULL slot reads 0x%02x 0x%02x, not 00 00" % (tag, data))
    return out


def status_str(st):
    names = ((ST_RUN, "RUN"), (ST_IRQ, "IRQ"), (ST_RX_AVAIL, "RX_AVAIL"), (ST_TX_FULL, "TX_FULL"),
             (ST_ERR, "ERR"), (ST_LINKERR, "LINKERR"))
    return "0x%02x [%s]" % (st, " ".join(n for b, n in names if st & b))


def linkerr_str(v):
    names = ((LINKERR_BADCMD, "BADCMD"), (LINKERR_OVERFLOW, "OVERFLOW"),
             (LINKERR_REJECTED, "IMEM_REJECTED"), (LINKERR_ABORTED, "ABORTED"))
    return "0x%x [%s]" % (v, " ".join(n for b, n in names if v & b))


class TickHost:
    """One Tick v2 chip behind a transport.

    Low level: one method per host-link command, one transaction each
    (``cfg_write``, ``cfg_read``, ``imem_write``, ``imem_read``, ``dmem_write``,
    ``dmem_read``, ``push``, ``pull``, ``nop``). Every transaction checks the
    live-chip marker of the STATUS byte and keeps it in ``last_status``.

    High level: registers (``enable``, ``run``, ``stop``, ``soft_reset``,
    ``tx_free``, ``rx_count``, ``linkerr``, ...), flow-controlled ``send`` and
    ``recv``, and ``load`` for a whole program + configuration.
    """

    def __init__(self, transport, chunk=64):
        self._xfer = transport.xfer if hasattr(transport, "xfer") else transport
        self.chunk = chunk         # max payload bytes per transaction (bridge line length)
        self.last_status = None

    # -- transactions -------------------------------------------------------------------
    def transact(self, tx):
        tx = bytes(tx)
        rx = bytes(self._xfer(tx))
        if len(rx) != len(tx):
            raise LinkError("transport returned %d bytes for %d" % (len(rx), len(tx)))
        st = rx[0]
        if st & ST_MARK_MASK != ST_MARK:
            raise NoChipError("STATUS 0x%02x: bits 1:0 are not 01 (no live chip on MISO)" % st)
        self.last_status = st
        return rx

    def nop(self):
        """Status poll: the STATUS byte."""
        return self.transact(enc_nop())[0]

    status = nop

    def cfg_write(self, addr, data):
        data = list(data)
        _check_range(addr, len(data), 256, "CFG")
        self.transact(enc_cfg_write(addr, data))

    def cfg_read(self, addr, n=1):
        _check_range(addr, n, 256, "CFG")
        return self.transact(enc_cfg_read(addr, n))[3:]

    def imem_write(self, waddr, words):
        words = list(words)
        _check_range(waddr, len(words), IMEM_WORDS, "IMEM")
        step = max(1, self.chunk // 2)
        for i in range(0, len(words), step):
            self.transact(enc_imem_write(waddr + i, words[i:i + step]))

    def imem_read(self, waddr, n):
        _check_range(waddr, n, IMEM_WORDS, "IMEM")
        out = []
        step = max(1, self.chunk // 2)
        for i in range(0, n, step):
            k = min(step, n - i)
            rx = self.transact(enc_imem_read(waddr + i, k))[3:]
            out.extend((rx[2 * j] << 8) | rx[2 * j + 1] for j in range(k))
        return out

    def dmem_write(self, addr, data):
        data = list(data)
        _check_range(addr, len(data), DMEM_BYTES, "DMEM")
        for i in range(0, len(data), self.chunk):
            self.transact(enc_dmem_write(addr + i, data[i:i + self.chunk]))

    def dmem_read(self, addr, n):
        _check_range(addr, n, DMEM_BYTES, "DMEM")
        out = b""
        for i in range(0, n, self.chunk):
            out += self.transact(enc_dmem_read(addr + i, min(self.chunk, n - i)))[3:]
        return out

    def push(self, t, data, cmd=False, last=False):
        """One PUSH transaction, no flow control: a byte that finds FIFO t full
        is dropped and sets LINKERR.OVERFLOW. LAST goes on the final byte only."""
        data = list(data)
        if not data:
            raise ValueError("push needs at least one byte")
        self.transact(enc_push(t, data, cmd, last))

    def pull(self, t, n=FIFO_DEPTH):
        """One PULL transaction of n slots -> the valid (tag, data) entries."""
        return decode_pairs(self.transact(enc_pull(t, n))[2:])

    # -- registers ------------------------------------------------------------------------
    def reg(self, addr):
        return self.cfg_read(addr, 1)[0]

    def chip_id(self):
        return self.reg(REG_ID)

    def tx_free(self, t):
        _check_thread(t)
        return self.reg(REG_TX_FREE[t])

    def rx_count(self, t):
        _check_thread(t)
        return self.reg(REG_RX_COUNT[t])

    def linkerr(self):
        return self.reg(REG_LINKERR)

    def clear_linkerr(self, bits=LINKERR_ALL):
        self.cfg_write(REG_LINKERR, [bits])

    def get_enable(self):
        return self.reg(REG_ENABLE) & 3

    def enable(self, mask):
        """ENABLE[1:0]: bit t enables thread t. A thread starts at its START_PC
        when enabled (after RUN)."""
        self.cfg_write(REG_ENABLE, [mask & 3])

    def ctrl(self):
        return self.reg(REG_CTRL)

    def set_ctrl(self, value):
        """CTRL acts at CS_n rise (RUN, SOFT_RESET, IRQ enables)."""
        self.cfg_write(REG_CTRL, [value & 0x3F])

    def run(self):
        self.set_ctrl((self.ctrl() & CTRL_IRQ_MASK) | CTRL_RUN)

    def stop(self):
        self.set_ctrl(self.ctrl() & CTRL_IRQ_MASK)

    def soft_reset(self):
        """Clears all four FIFOs (FIFO-04). Threads keep running (G3-Q1)."""
        self.set_ctrl(self.ctrl() | CTRL_SOFT_RESET)

    def set_irq(self, rx=False, err=False, rx_t0=False, rx_t1=False):
        v = self.ctrl() & (CTRL_RUN)
        v |= (CTRL_IRQ_EN_RX if rx else 0) | (CTRL_IRQ_EN_ERR if err else 0)
        v |= (CTRL_IRQ_EN_RX_T[0] if rx_t0 else 0) | (CTRL_IRQ_EN_RX_T[1] if rx_t1 else 0)
        self.set_ctrl(v)

    def read_cfg_block(self, t):
        _check_thread(t)
        return self.cfg_read(THREAD_BASE[t], THREAD_BYTES)

    def write_cfg_block(self, t, block):
        """The 0x1E configuration bytes of thread t (rejected with ERR.CFG while
        the thread is enabled, CFG-02)."""
        _check_thread(t)
        block = list(block)
        if len(block) != THREAD_BYTES:
            raise ValueError("a thread block is %d bytes" % THREAD_BYTES)
        self.cfg_write(THREAD_BASE[t], block)

    # -- checks ---------------------------------------------------------------------------
    def probe(self):
        """NOP + ID: raises NoChipError / TickError unless a v2 chip answers."""
        self.nop()
        cid = self.chip_id()
        if cid != ID_V2:
            raise TickError("ID 0x%02x is not Tick v2 (0x%02x)" % (cid, ID_V2))
        return cid

    def check_link(self, clear=True):
        """Raise LinkError if any LINKERR bit is set (and clear them first)."""
        v = self.linkerr()
        if v:
            if clear:
                self.clear_linkerr(v)
            raise LinkError("LINKERR " + linkerr_str(v))

    # -- flow-controlled data ---------------------------------------------------------------
    def send(self, t, data, cmd=False, last=False, max_polls=10000, wait=None):
        """Push all of ``data`` to thread t without overflow: each transaction
        sends at most TX_FREE bytes. LAST marks the final byte of ``data`` only.
        ``wait()`` is called between polls of a full FIFO (e.g. a sleep)."""
        data = list(data)
        i, polls = 0, 0
        while i < len(data):
            free = self.tx_free(t)
            if free == 0:
                polls += 1
                if polls > max_polls:
                    raise FlowTimeout("thread %d does not take data (TX_FREE 0)" % t)
                if wait:
                    wait()
                continue
            k = min(free, len(data) - i, self.chunk)
            self.push(t, data[i:i + k], cmd=cmd, last=last and i + k == len(data))
            i += k

    def recv(self, t):
        """Everything thread t has pushed so far: [(tag, data)]."""
        n = self.rx_count(t)
        return self.pull(t, n) if n else []

    def recv_until(self, t, n=None, tag=None, max_polls=10000, wait=None):
        """Pull until n entries arrived, or an entry with ``tag`` (included)."""
        out = []
        for _ in range(max_polls):
            for e in self.pull(t, FIFO_DEPTH):
                out.append(e)
                if (n is not None and len(out) >= n) or (tag is not None and e[0] == tag):
                    return out
            if wait:
                wait()
        raise FlowTimeout("thread %d: %d entries after %d polls" % (t, len(out), max_polls))

    # -- whole program ----------------------------------------------------------------------
    def halt(self):
        """RUN off, both threads disabled, link errors cleared: the state in
        which IMEM, DMEM and configuration can be written."""
        self.stop()
        self.enable(0)
        self.clear_linkerr()

    def start(self, mask=3):
        """RUN, then ENABLE. This order matters: a thread enabled while RUN is 0
        does not drive its pins' idle levels when RUN rises (PIN-07 idle drive
        happens at enable, and PIN-06 masks it while RUN = 0); its push-pull
        pins stay undriven until the program first sets them. Gate 5 finding."""
        self.run()
        self.enable(mask)

    def load(self, words, cfg_bytes, dmem=None, enable=None, start=True, verify=True,
             ctrl_irq=None, preload=None, check_err=True):
        """Load a program and start it; returns the STATUS byte after the start.

        ``words``: IMEM image from address 0 (``Image.words``); ``cfg_bytes``:
        the 0x50-byte map (``Cfg2.to_bytes()``), of which the two thread blocks
        are written; ``dmem``: optional bytes from address 0. ``enable``: thread
        mask (default 0b11). ``preload``: {thread: bytes} pushed into the host
        -> thread FIFOs before the threads start (at most 8 each), for programs
        that need data at once (an SPI target's first reply).

        Steps: halt (RUN off, threads off, LINKERR cleared), IMEM (+ read
        back), DMEM (+ read back), both thread blocks (+ read back), IRQ
        enables, soft reset (empty FIFOs), preload, LINKERR check, then RUN and
        ENABLE (``start``). ``check_err``: raise ConfigError if STATUS.ERR is
        set right after the start (CFG-06 rejected the configuration, or the
        program flagged an error at once); the threads are left running.
        """
        words = list(words)
        cfg_bytes = bytes(cfg_bytes)
        if len(cfg_bytes) < CFG_BYTES:
            raise ValueError("cfg_bytes must hold the whole 0x50-byte map")
        self.halt()
        self.imem_write(0, words)
        if verify:
            back = self.imem_read(0, len(words))
            if back != words:
                bad = [i for i in range(len(words)) if back[i] != words[i]]
                raise LinkError("IMEM read-back differs at words %r" % (bad[:8],))
        if dmem is not None:
            dmem = list(dmem)
            self.dmem_write(0, dmem)
            if verify and list(self.dmem_read(0, len(dmem))) != dmem:
                raise LinkError("DMEM read-back differs")
        for t in range(N_THREADS):
            blk = cfg_bytes[THREAD_BASE[t]:THREAD_BASE[t] + THREAD_BYTES]
            self.write_cfg_block(t, blk)
            if verify and self.read_cfg_block(t) != blk:
                raise LinkError("thread %d configuration read-back differs" % t)
        self.set_ctrl(CTRL_SOFT_RESET | ((ctrl_irq or 0) & CTRL_IRQ_MASK))
        if preload:
            for t in sorted(preload):
                data = list(preload[t])
                if len(data) > FIFO_DEPTH:
                    raise ValueError("preload of thread %d: at most %d bytes" % (t, FIFO_DEPTH))
                if data:
                    self.push(t, data)
        self.check_link()
        if not start:
            return self.nop()
        self.start(3 if enable is None else enable)
        st = self.nop()
        if check_err and st & ST_ERR:
            raise ConfigError("ERR right after start, STATUS " + status_str(st) +
                              ": configuration rejected (CFG-06) or the program flagged an error")
        self.check_link()
        return st
