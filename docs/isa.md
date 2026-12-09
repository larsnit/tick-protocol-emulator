# Protocol Emulator ASIC — ISA v0.2 ("Tick")

> **Superseded by v1.0** — see [ISA v1.0 (Tick v2)](#isa-v10-tick-v2) below for opcodes, encodings, SPRs and jump conditions. The remaining sections are kept as the v0.2 narrative reference.

> **Superseded by v1.0** — see [ISA v1.0 (Tick v2)](#isa-v10-tick-v2) below for opcodes, encodings, SPRs and jump conditions. The remaining sections are kept as the v0.2 narrative reference.

*v0.1 written 29 September 2026; updated to v0.2 on 30 September 2026 after the
repo review.*

**Status: draft, not frozen.** The ISA freezes only when every baseline program
passes on the ISS against a protocol model *and* in cycle lockstep between the
ISS and the RTL.

This document is the complete ISA specification. The software encoding table in
`sw/tick/isa.py` must match it; the cycle-accurate ISS in `sw/tick/iss.py` is the
executable reference.

---

## ISA v1.0 (Tick v2)

Generated from `sw/tick/isa.py` by `scripts/gen_isa_tables.py`. Do not edit the
tables by hand — change `isa.py` and re-run the script (ISS-04).

<!-- BEGIN ISA_V1_TABLES -->
### Opcodes

| Op | Code | Notes |
|---|---|---|
| SET | `0b0000` | `SET[.T][.E]` |
| IN | `0b0001` | `IN[.T]` |
| WAIT | `0b0010` | `WAIT` / `WAIT.Q` (Q bit) |
| JMP | `0b0011` | 7-bit address |
| LDI | `0b0100` |  |
| ALU | `0b0101` | MOV ADD SUB AND OR XOR CMP SHR |
| XFER | `0b0110` | n−1 stored |
| PULL | `0b0111` | `PULL[.NB]` |
| PUSH | `0b1000` |  |
| MFS | `0b1001` |  |
| MTS | `0b1010` |  |
| LDM | `0b1011` | `LDM` / `STM` (store bit) |
| ALUI | `0b1100` | ADDI ANDI XORI CMPI |
| *(reserved)* | `0b1101`–`0b1111` | NOP + sticky `ERR.ILL` (CORE-13) |

### Jump conditions

| Code | Name | Meaning |
|---|---|---|
| 0 | AL | Always |
| 1 | Z | Zero |
| 2 | NZ | Not zero |
| 3 | C | Carry / last bit set |
| 4 | NC | Carry / last bit clear |
| 5 | r1-- | `r1--`; jump if was non-zero |
| 6 | E0 | Event 0 from last WAIT |
| 7 | E1 | Event 1 from last WAIT |
| 8 | E2 | Event 2 from last WAIT |
| 9 | E3 | Event 3 from last WAIT |
| 10 | TK | Tick ended the last WAIT |
| 11 | LAST | Last PULL carried LAST |
| 12 | CMD | Last PULL was a command byte |
| 13 | HE | Host FIFO empty |
| 14 | ERR | Any sticky error |
| 15 | ARB | Sticky `ERR.ARB` |

### Special registers (SPR)

| Code | Name | Access | Meaning |
|---|---|---|---|
| 0 | RX | R | Engine result low byte |
| 1 | RXH | R | Engine result high bits |
| 2 | TIME_L | R | TIME low (latches TIME_H) |
| 3 | TIME_H | R | TIME high latched |
| 4 | EVF | R | Events from last WAIT |
| 5 | ERR | R/W | Sticky errors (W1C); bit 6 = ILL |
| 6 | PER_L | W | Period low |
| 7 | PER_M | W | Period mid |
| 8 | PER_H | W | Period high |
| 9 | PHASE_L | W | Phase low |
| 10 | PHASE_H | W | Phase high |
| 11 | ECFG | R/W | Engine config alias |
| 12 | PC | R/W | PC; write = computed jump |
| 13 | ID | R | Version / IMEM / thread count |
| 14 | EVCLR | R/W | Latched-edge pending / clear |
| 15 | SIG | R/W | Write: SIG pending on other thread; read: 0 |

### Encoding

| Syntax | Encoding |
|---|---|
| `SET[.T][.E] mask, val` | `0000 T E mmmm vvvv --` |
| `IN[.T] lp` | `0001 T - ll ----------` |
| `WAIT evmask[, tc]` | `0010 tt eeeee 0 -----` |
| `WAIT.Q evmask[, tc]` | `0010 tt eeeee 1 -----` |
| `JMP cond, addr` | `0011 cccc aaaaaaa -` |
| `LDI rd, imm8` | `0100 dd -- iiiiiiii` |
| `ALU fn rd, rs` | `0101 fff dd ss -----` |
| `XFER [rs,] n, mode` | `0110 ss nnnn mm ----` |
| `PULL[.NB] rd` | `0111 dd b ---------` |
| `PUSH rs, tag` | `1000 ss gg --------` |
| `MFS rd, spr` | `1001 dd rrrr ------` |
| `MTS spr, rs` | `1010 ss rrrr ------` |
| `LDM rd, [rb+off]` | `1011 0 dd bb oooooo -` |
| `STM rs, [rb+off]` | `1011 1 ss bb oooooo -` |
| `ADDI/ANDI/XORI/CMPI rd, imm8` | `1100 ff dd iiiiiiii` |
| reserved | `1101`–`1111` |

### ERR bits, event kinds, ALUI, WAIT `tc`, ALU fn

| Bit | Name |
|---|---|
| 0 | MISS |
| 1 | UNDER |
| 2 | OVERRUN |
| 3 | ARB |
| 4 | MAP |
| 5 | CFG |
| 6 | ILL |

| Kind | Name |
|---|---|
| 0 | LEVEL_LOW |
| 1 | LEVEL_HIGH |
| 2 | EDGE_RISE |
| 3 | EDGE_FALL |
| 4 | QUAL_FALL_WHILE_HIGH |
| 5 | QUAL_RISE_WHILE_HIGH |
| 6 | HOST_DATA |
| 7 | HOST_SPACE |
| 8 | SIG |

| `ff` | Mnemonic |
|---|---|
| `00` | ADDI |
| `01` | ANDI |
| `10` | XORI |
| `11` | CMPI |

| `tc` | Name |
|---|---|
| `00` | (none) |
| `01` | rearm |
| `10` | stop |
| `11` | idle |

| Code | ALU fn |
|---|---|
| 0 | MOV |
| 1 | ADD |
| 2 | SUB |
| 3 | AND |
| 4 | OR |
| 5 | XOR |
| 6 | CMP |
| 7 | SHR |
<!-- END ISA_V1_TABLES -->

---

## 0. What changed from v0.1

| Item | Change |
|---|---|
| Context enable | Each context has a host-controlled `enabled` bit. A disabled context never issues |
| Timed-queue ordering | A new timed op goes into the queue **after** the current cycle's tick has been applied (post-tick state). ISS and RTL must do exactly the same |
| Tick-consuming WAIT | A `WAIT` with TICK in its mask is a real queue entry that consumes a tick. Three new rules: same-cycle event and tick; starting a stopped timer; illegal combinations |
| MFS RX carry | `MFS rd, RX` always sets `C := result[8]` |
| Engine clock | **Approved (§4):** two ticks per bit in both roles; CLK_EN/CLK_LP/CPOL/CPHA; pin-edge ticks share the input sync path; effective tick pin = CLK_LP when CLK_EN && pin-edge |
| XFER width | `XFER` out/both: 1–8 bits; in: 1–16 bits |
| Engine pin selection | Engine pins (DOUT, DIN, CLK) are chosen per context, not hard-wired to LP0/LP1 |
| — | Read-back latency fixed at **3 cycles** |

---

## 1. Core idea: every timed action waits for a tick

1. **Each context has one tick stream.** Its source is either:
   - the timer, which ticks every `PER` cycles (fractional period, phase set when
     the timer is re-armed), or
   - an edge on an external pin, such as SCLK. With the engine clock enabled (§4),
     **both** edges of the clock pin are ticks.
2. **Timed operations take ticks strictly in program order.** Timed operations are
   `SET.T`, `IN.T`, each bit of an `XFER` job (two ticks per bit when the engine
   clock is on), and a `WAIT` that includes TICK. The k-th timed operation gets
   the k-th tick.
   - The hardware holds one operation waiting for its tick (*active*), plus one
     queued behind it (*pending*).
   - A new post goes into the first free slot **after** this cycle's tick has been
     applied. So an op posted in the same cycle that the active op completes
     becomes the new active op, never a stranded pending one.
   - Invariant: the pending slot is only ever full when the active slot is full.
   - If both slots are full, the next post stalls the program, not the wire.
3. **A timed action happens on its tick cycle**, plus a fixed output delay L,
   whatever instructions ran in between. **This is the headline property.**
   **Read-back latency** (constant `READBACK_LATENCY` in `sw/tick/isa.py`, value 3):
   - Every use of an input pin goes through **one path**: the same 2 synchroniser
     flip-flops, then the same optional 3-sample majority glitch filter when that
     logical pin has the filter enabled. There is no second, faster path for
     events vs `IN` / `IN.T` / XFER samples / pin-edge ticks.
   - An external pin change during cycle *M* is first visible to that shared logic
     in cycle *M+2*. With the glitch filter on, the majority needs one extra
     agreeing sample, so visibility is cycle *M+3*.
   - A context's own output, changed by an instruction in cycle *N*, is first
     visible to an IN in cycle *N+3* (one cycle of own-drive feedback delay into
     the same 2-flop synchroniser path; glitch filter adds the same extra cycle
     when enabled).
   - **IN / IN.T / XFER sample markers (M+4 vs M+6):** the sample itself lands at
     *M+2* (or *M+3* with glitch). A program that does `IN` → `JMP C` → `SET`
     marker on a pad therefore lights the marker at **M+4** on the ISS end-of-
     cycle capture model and on the **registered** `uio_out`/`uio_oe` pads when
     compared with the measured one-cycle pad lag (`ALIGN = 1`). **M+6** is an
     alignment artefact: refreshing the ISS synchroniser mid-cycle (so the ISS
     sees the pin one cycle early) and then comparing to registered pads
     *without* that pad lag makes the marker appear two cycles late. Do not
     treat M+6 as a second architectural latency.
4. **A stopped timer restarts in one of two ways:**
   - at an event: `WAIT ev, rearm` sets tick 0 to event time + `PHASE`. The
     hardware does this at the event cycle, not when the instruction resumes;
   - at the first timed operation posted (this includes a tick-`WAIT`, and a
     `SET.T` / `IN.T` / `XFER` posted by a trap vector in the trap cycle):
     tick 0 = post time + `PHASE`. When `PHASE = 0` there is no phase countdown
     — tick 0 is one `PER` after the post (period accumulator from zero). When
     `PHASE ≥ 1`, tick 0 is exactly `PHASE` cycles after the post.
     **Pin-edge tick source:** the same post still sets `timer_run` (arms
     "running"), even though ticks come from the pin. That is what makes
     rule 5 (MISS / stretch) apply between START and the next timed job — e.g.
     an I2C target stretching SCL while the host is late. Idle waits that must
     *not* arm MISS (deselected SPI CS, I2C bus idle) use `WAIT …, idle`
     (`tc=idle`) so the timer stays stopped while pin edges continue.
5. **A tick that passes with nothing in the active slot, while the timer runs,
   sets `MISS`.** A per-context policy decides what happens next:
   - *flag and continue*: stay on the tick grid;
   - *trap*: cancel the queue, drive pins to their idle values, **stop the
     timer** (clear phase leftover and period accumulator — phase is not
     preserved), and push an error to the host. Event traps do the same stop.
     If the trap vector itself posts a timed op (`SET.T` / `IN.T` / `XFER` /
     tick-`WAIT`) in that same cycle, the post **restarts** the timer under
     rule 4: tick 0 = post time + `PHASE` (`PHASE = 0` means no phase delay,
     so tick 0 is one `PER` after the post). Stop and start in the same cycle
     must both take effect;
   - *send default*: e.g. 0xFF for an SPI target;
   - *stretch*: hold **only** the configured clock logical pin (`CLK_LP`) low
     (open-drain drive-0) until a timed job is consumed (SET.T / IN.T / XFER /
     tick-WAIT); other open-drain pins are untouched. Used e.g. for an I2C target.
6. **Tick-`WAIT` rules:**
   - **Completion by tick:** when the wait entry is active and its tick arrives,
     the tick is consumed, `EVF.TICK` is set, `tc` is applied, and there is **no
     MISS**.
   - **Completion by event:** if another event in the mask fires first, the WAIT
     ends with that event in `EVF`, and the wait entry is removed from the queue.
     That is always safe: the context stalls right after posting it, so it's the
     last entry.
   - **(a) Event and tick in the same cycle** while the wait entry is active: the
     tick is consumed, `EVF` gets both bits, and there's no MISS.
   - **(b) Timer stopped:** posting the wait entry starts the timer (rule 4).
   - **(c) Illegal:** TICK in the mask together with `tc = rearm` or `tc = idle`,
     because those encodings stop the timer the WAIT is waiting on. The
     assembler rejects it; the ISS raises. If a program uses the encoding
     anyway, the hardware does not trap: it posts the timed WAIT and issues
     both the soft stop (`tc`) and the timed-post start; start wins after stop
     in the same cycle so the timer keeps running, and when the wait completes
     by tick the stored `tc` is applied as usual (`idle` stops, `rearm` rearms).

**Consequences:**
- While the timer is stopped, an empty host FIFO is just idle. While it runs, an
  empty queue is an error. That is exactly the distinction PIO's `FDEBUG.TXSTALL`
  cannot make.
- Nothing ever compares absolute times: each tick comes from a down-counter that
  reloads, so there's no wrap-around comparison problem.
- Controllers and targets use the same instructions; only the tick source differs.
  With two ticks per bit in both roles (§4), the engine also behaves the same.

---

## 2. Machine state

### Per context (2 contexts)
- **Control:** `enabled` bit, written by the host. A disabled context never
  issues and never pulls host data.
- **Registers:** PC (6 bits, relative to the context's base address, so programs
  can be loaded anywhere); four 8-bit registers r0–r3.
- **Flags:** Z, C, EVF (which events ended the last WAIT), LAST and CMD (host
  flags from the last PULL).
- **Timer:** `PER` (20.4 fixed point), `PHASE`, and a 16-bit `TIME` counter of
  cycles since the last re-arm.
- **Timed queue:** active + pending slot. Entry kinds: SET, IN, XFER, WAIT.
- **Bit engine:** 16-bit shift register; a result latch with an overrun flag.
  Pin roles DOUT, DIN and (§4) CLK are logical-pin selections in the static setup.
- **Error flags (sticky):** MISS, UNDER, OVERRUN, ARB, MAP (dual logical→physical),
  CFG (config write while enabled / clock-pin mismatch).
- **Four logical pins (LP0–LP3).** Each maps to any physical pin and has:
  - a mode: input, push-pull or open-drain;
  - an idle value, driven after a trap.
- **Four event selectors (EV0–EV3).** Each has a source:
  - a pin level or edge;
  - a *qualified* edge, e.g. "SDA falls while SCL is high";
  - host data available, or host space available.

  Any event can be marked as a trap with its own vector address.

  **Edge delivery (config bit PULSE / LATCHED on each selector):**
  - **PULSE (default):** an edge is visible for one cycle only. If no `WAIT` is
    checking that cycle, the edge is lost.
  - **LATCHED:** the edge sets a per-event *pending* flag. Pending is cleared
    when (1) a `WAIT` ends and reports that event in `EVF`, (2) the program
    writes 1 to that bit in `EVCLR` (SPR 14), or (3) **that event's** trap is
    taken (only that bit; other pending flags stay). Pending flags are also
    cleared when **RUN rises** (host `ui[3]` 0→1). The pin synchroniser runs
    every clock, including while `RUN=0`: only the first sync flop samples the
    pad; the second sync flop and the glitch-filter history shift from the
    prior sync stage and never load the raw pad. While stopped, and again on
    the RUN rising edge, the edge detectors' previous-sample register loads
    from the **synchronised** level (`lp_in`), so load-bus traffic while
    `RUN=0` is filtered by the continuous sync chain and cannot leave a
    phantom edge or a pending flag for the first instruction. **Pin** event
    traps (level / edge / qualified edge) are also suppressed on that
    rising-RUN cycle; `HOST_DATA` and `HOST_SPACE` traps are **not**
    suppressed — they do not use the pin path. The ISS matches: sync settles
    under the current pads, then only edge history is latched from the
    synchronised value when a context enable bit rises.
  - Level events and host-data / host-space are never latched (they are levels).
  - Traps still fire from the live edge on the cycle it occurs; they do not wait
    on pending.
  - **Same-cycle trap priority:** event traps beat the MISS trap; among events,
    the lower event number wins. `EVF` reports the winning event. A MISS trap
    clears no latched pending flags.

### Shared
- 64 × 16-bit instruction memory, split between the contexts by base/bound
  registers.
- Host FIFOs of 10-bit words: 8 data bits + LAST + CMD.
- A free-running cycle counter.
- 2-flop synchronisers and optional 3-sample majority filters on all inputs
  (one shared path for every consumer — see read-back latency above).
- Scheduling: one instruction issued per cycle. Enabled contexts take turns;
  a waiting or disabled context is skipped. With one enabled context, it issues
  every cycle.

### Static setup vs runtime state
Static setup (pin map, engine pins, event selectors, tick source, error policies,
enable mask, engine-clock fields) is written by the host at load time through the
**configuration register map** (§2.1). Only values that change while a program
runs go through instructions (PER/PHASE/ECFG via MTS, etc.).

### Host link (4-pin SPI)

Approved 17 October 2026 (v0.2). The host (e.g. RP2040 on the Tiny Tapeout
demo board) uses this link to load programs, configure the chip, start/stop,
and stream data **while contexts run**. All 8 `uio` pins are protocol-only.

#### Pins

| Pin | Signal | Direction | Notes |
|---|---|---|---|
| `ui[0]` | SCLK | in | from host |
| `ui[1]` | MOSI | in | host → chip |
| `ui[2]` | CS_n | in | active low; frames one transaction |
| `ui[3..7]` | — | in | reserved, tie low |
| `uo[0]` | MISO | out | chip → host; always driven (`uo` is not tri-state) |
| `uo[1]` | IRQ | out | high while an enabled interrupt condition holds |
| `uo[2]` | RUN | out | mirrors `CTRL.RUN` |
| `uo[3]` | ERR | out | sticky core ERR register non-zero |
| `uo[4]` | MISS | out | sticky MISS (context 0) |
| `uo[5]` | TICK | out | tick pulse (context 0), for scope debugging |
| `uo[6..7]` | — | out | reserved (0) |

#### Electrical and timing

- **SPI mode 0** (CPOL = 0, CPHA = 0), MSB first, 8-bit bytes. Host samples
  MISO on the rising edge; the chip changes MISO after the falling edge.
- **One clock domain.** SCLK, MOSI and CS_n are oversampled by the core clock
  through 2-flop synchronisers and edge detectors (no CDC).
- **Maximum SCLK = f_clk / 8** (6.25 MHz @ 50 MHz; 4.5 MHz @ 36 MHz).
  Recommended: f_clk / 10 (5 MHz @ 50 MHz; 3.6 MHz @ 36 MHz). The chip sees a
  falling edge ~3 cycles late and needs ~1 more to drive MISO, within half an
  SCLK period. Core `f_clk`: 50 MHz nominal, ≈ 36 MHz guaranteed at the slow
  STA corner (see README Timing).
- **CS timing (core clock cycles):** CS_n fall → first SCLK rise ≥ 4; last
  SCLK fall → CS_n rise ≥ 4; CS_n high between transactions ≥ 4.
- **Throughput at f_clk/10 SCLK:** ≈ 600 kB/s pushes / ≈ 300 k entries/s pulls
  at 50 MHz (5 MHz SCLK); ≈ 430 kB/s / ≈ 220 k entries/s at 36 MHz (3.6 MHz
  SCLK). (2 bytes per entry.)

#### Transaction format

```
CS_n  ‾‾\______________________________________________/‾‾
MOSI      [ CMD ][ ARG ][ ... payload / dummy ... ]
MISO      [STATUS][  0  ][ ... read data ...      ]
```

- Byte 1: host sends command; chip returns STATUS (§ below), snapshotted on
  CS_n fall.
- **Reads:** one dummy byte after the last command/address byte before data.
- **Auto-increment** on multi-byte CFG/IMEM transfers.
- CS_n rising ends the transaction; a partial byte is discarded. Multi-byte
  units commit only when complete.

| Code | Name | Host sends after CMD | Host receives | Notes |
|---|---|---|---|---|
| `0x00` | NOP | — | — | Status poll |
| `0x01` | CFG_WRITE | ADDR, D0, D1, … | — | Auto-inc; write to enabled context → `ERR.CFG` |
| `0x02` | CFG_READ | ADDR, dummy, then clocks | D0, D1, … | Auto-inc |
| `0x03` | IMEM_WRITE | WADDR (0–63), HI0, LO0, … | — | Word after LO; rejected while owning context enabled |
| `0x04` | IMEM_READ | WADDR, dummy, then clocks | HI0, LO0, … | Shares the fetch port; rejected while owning context enabled |
| `0x10`–`0x13` | PUSH | data bytes | — | Bit1=CMD on all bytes; bit0=LAST on final byte (see below) |
| `0x20` | PULL | dummy, then clocks | TAGBYTE, DATA, … | |
| others | — | — | — | Ignored until CS_n rise; `LINKERR.BADCMD` |

**PUSH with LAST:** each received byte is held one byte time. The next byte
pushes the held byte without LAST; CS_n rise pushes the held byte with LAST
if command bit 0 was set. Full FIFO → drop + `LINKERR.OVERFLOW`.

**PULL:** each entry is `TAGBYTE = {VALID,0,0,0,0,0,TAG[1:0]}` then `DATA`.
Empty → VALID=0, DATA=0, nothing consumed. Entry consumed only after both
bytes leave; CS_n abort mid-pair loses nothing.

#### STATUS byte (during every command byte)

| Bit | Meaning |
|---|---|
| 7 | RUN |
| 6 | IRQ (same as the pin) |
| 5 | RX_AVAIL |
| 4 | TX_FULL |
| 3 | ERR (sticky core) |
| 2 | LINKERR |
| 1 | 0 |
| 0 | 1 |

Bits 1:0 fixed so a host can detect a live chip vs floating/stuck MISO.

#### Interrupt

`IRQ = (IRQ_EN_RX & RX_AVAIL) | (IRQ_EN_ERR & (ERR | LINKERR))` — level,
clears when the host drains RX or clears errors.

#### Access rules

| Situation | Behaviour |
|---|---|
| CFG_WRITE to enabled context | rejected, `ERR.CFG` |
| IMEM_WRITE while owning context enabled | rejected, `LINKERR.IMEM_REJECTED` |
| IMEM_READ while owning context enabled | rejected, `LINKERR.IMEM_REJECTED` (fetch port is shared) |
| PUSH / PULL / status / shared regs | allowed running or not |
| CS_n mid-byte | partial byte discarded |
| CS_n mid multi-byte unit | unit discarded / entry kept; `LINKERR.ABORTED` |
| Unknown command | ignore rest; `LINKERR.BADCMD` |
| `rst_n` | link active; RUN=0; contexts disabled; pins inputs |

`RUN` is **register-only** (`CTRL.RUN`); there is no RUN input pin (`uo[2]`
mirrors it). CTRL writes take effect on CS_n rise so RUN does not start mid-frame.

**SPI RUN → first execute (measured):** writing `CTRL.RUN=1` takes effect on the
CS_n-rise that completes that CTRL frame. That same core-clock edge raises
`uo[2]`. The **next** rising `clk` is the first core execute edge (sync snap of
pin inputs + first instruction). ISS cycle 0 is that execute edge — one cycle
after `uo[2]` rises (`UO_RUN_LEAD_CYCLES = 1` in the RTL harness). This is a
fixed property of the SPI host link (the former parallel-bus RUN pin had a
non-executing run-rise cycle instead).

### 2.1 Configuration registers

#### v2 map (CFG-07)

Generated from `sw/tick/cfg2.py` by `scripts/gen_isa_tables.py`.

<!-- BEGIN CFG_V2_MAP -->
#### Shared (`0x00`–`0x0F`)

| Addr | Name | Access | Bits |
|---|---|---|---|
| `0x00` | ENABLE | R/W | `[1:0]` thread enables |
| `0x01` | CTRL | R/W | `[0]` RUN, `[1]` SOFT_RESET, `[2]` IRQ_EN_RX, `[3]` IRQ_EN_ERR; `[5:4]` IRQ_EN_RX per thread |
| `0x02` | TX_FREE0 | R | free entries host → T0 (0–8) |
| `0x03` | RX_COUNT0 | R | entries T0 → host (0–8) |
| `0x04` | LINKERR | R/W1C | as v1 |
| `0x05` | ID | R | CFG-08 (`ID_V2`) |
| `0x06` | TX_FREE1 | R | free entries host → T1 |
| `0x07` | RX_COUNT1 | R | entries T1 → host |
| `0x08`–`0x0F` | — | — | reserved |

#### Thread block (thread *t* at `0x10 + 0x20·t` + offset)

| Off | Name | Bits |
|---|---|---|
| `0x00` | PINMAP_LO | `[2:0]` LP0 phys, `[6:4]` LP1 phys |
| `0x01` | PINMAP_HI | `[2:0]` LP2, `[6:4]` LP3 |
| `0x02` | PINMODE | per LP `[1:0]`: 00 in, 01 push-pull, 10 open-drain |
| `0x03` | PINIDLE | `[3:0]` |
| `0x04` | ENGINE | `[1:0]` DOUT_LP, `[3:2]` DIN_LP, `[5:4]` CLK_LP, `[6]` MSB_FIRST, `[7]` CLK_EN |
| `0x05` | CLKCFG | `[0]` CPOL, `[1]` CPHA, `[2]` CLK_FOLLOW |
| `0x06` | TICK | `[0]` source, `[1]` rise, `[3:2]` tick_pin LP |
| `0x07` | MISS | `[1:0]` policy |
| `0x08` | DEFAULT | `[7:0]` |
| `0x09` | PER_L | 20.4 fixed point |
| `0x0A` | PER_M | 20.4 fixed point |
| `0x0B` | PER_H | 20.4 fixed point |
| `0x0C` | PHASE_L |  |
| `0x0D` | PHASE_H |  |
| `0x0E` | START_PC | `[6:0]` |
| `0x0F` | MISS_VEC | `[6:0]` |
| `0x10` | EV0_CFG | `[3:0]` kind, `[5:4]` pin, `[7:6]` qual |
| `0x11` | EV0_TRAP | `[0]` trap en, `[7:1]` vector |
| `0x12` | EV1_CFG | same as EV0_CFG |
| `0x13` | EV1_TRAP | same as EV0_TRAP |
| `0x14` | EV2_CFG | same as EV0_CFG |
| `0x15` | EV2_TRAP | same as EV0_TRAP |
| `0x16` | EV3_CFG | same as EV0_CFG |
| `0x17` | EV3_TRAP | same as EV0_TRAP |
| `0x18` | GLITCH | `[3:0]` per-LP filter enable |
| `0x19` | EV_LATCH | `[3:0]` per event LATCHED |
| `0x1A` | SMP_DLY | `[3:0]` |
| `0x1B` | DRV_DLY | `[5:0]` |
| `0x1C` | OE_GATE | `[3:0]` LP mask, `[5:4]` event index |
| `0x1D` | ARB_TRAP | `[0]` trap en, `[7:1]` vector |
| `0x1E`–`0x1F` | — | reserved |

`ID` = `0x39` (CFG-08): `[7:4]` revision 3, `[3:2]` IMEM size code 2 (=128), `[1:0]` threads−1.
<!-- END CFG_V2_MAP -->

Byte address space with a **read port and a write port**:
`(cfg_we, cfg_re, cfg_addr[7:0], cfg_wdata[7:0], cfg_rdata[7:0])`.

**Flat addressing (no CTX_SEL):** shared registers below `0x10`; context 0 at
`0x10`–`0x2F`; context 1 at `0x30`–`0x4F`. Offset within a context block is
`address − context base` (same layout for both).

**Reset:** every context **disabled**; every logical pin **input** (OE off).
`PER`/`PHASE` reset to implementation defaults (e.g. PER=8.0); other fields 0.

**Writes to an enabled context are ignored** and set sticky `ERR.CFG` (bit 5).
Disable the context (or leave it disabled at load time) before writing its
block. Shared registers (`0x00`–`0x0F`) are always writable.

**`PER` / `PHASE`:** the config-map bytes and `MTS PER_*` / `MTS PHASE_*` are
the **same registers**. The host loads the initial value; the program may
overwrite them at run time.

**Effective tick pin (combinational):** each cycle,
`effective_tick_lp = (CLK_EN && tick source == pin-edge) ? CLK_LP : TICK.tick_pin`.
In engine-clock target mode the `TICK.tick_pin` field is simply ignored — it is
not rewritten and a mismatch does **not** set `ERR.CFG`. The same rule applies
whether `CLK_EN` was set via the config map or `MTS ECFG`.

#### Shared (`0x00`–`0x0F`)

| Addr | Name | Access | Bits / meaning |
|---|---|---|---|
| `0x00` | ENABLE | R/W | `[1:0]` context enables |
| `0x01` | CTRL | R/W | bit 0 RUN; bit 1 SOFT_RESET (self-clearing: clears queues, FIFOs, PC, flags, pending events; keeps IMEM and configuration); bit 2 IRQ_EN_RX; bit 3 IRQ_EN_ERR |
| `0x02` | TX_FREE | R | free entries in host → program FIFO (0–8) |
| `0x03` | RX_COUNT | R | entries in program → host FIFO (0–8) |
| `0x04` | LINKERR | R/W1C | bit 0 BADCMD, bit 1 OVERFLOW, bit 2 IMEM_REJECTED, bit 3 ABORTED |
| `0x05` | ID | R | version / build ID |
| `0x06`–`0x0F` | — | — | Reserved |

#### Context block (ctx0 = `0x10`+off, ctx1 = `0x30`+off)

| Off | Name | Bits | Meaning |
|---|---|---|---|
| `0x00` | PINMAP_LO | `[2:0]` LP0 phys, `[6:4]` LP1 phys | Physical pin 0–7 |
| `0x01` | PINMAP_HI | `[2:0]` LP2, `[6:4]` LP3 | |
| `0x02` | PINMODE | per LP `[1:0]`: `00` in, `01` push-pull, `10` open-drain | |
| `0x03` | PINIDLE | `[3:0]` | Idle level after trap |
| `0x04` | ENGINE | `[1:0]` DOUT_LP, `[3:2]` DIN_LP, `[5:4]` CLK_LP, `[6]` MSB_FIRST, `[7]` CLK_EN | |
| `0x05` | CLKCFG | `[0]` CPOL, `[1]` CPHA | Ignored if `CLK_EN=0` |
| `0x06` | TICK | `[0]` source (`0` timer, `1` pin), `[1]` rise (ignored if `CLK_EN`), `[3:2]` tick_pin LP | See effective tick pin above |
| `0x07` | MISS | `[1:0]` policy, `[7:2]` trap vector | Policy: `0` flag, `1` trap (uses **this** vector, not EV0), `2` send-default, `3` stretch |
| `0x08` | DEFAULT | `[7:0]` | Default byte for send-default / `PULL.NB` |
| `0x09` | PER_L | `[7:0]` | Same register as `MTS PER_L` |
| `0x0A` | PER_M | `[7:0]` | Same as `MTS PER_M` |
| `0x0B` | PER_H | `[3:0]` | Same as `MTS PER_H` |
| `0x0C` | PHASE_L | `[7:0]` | Same as `MTS PHASE_L` |
| `0x0D` | PHASE_H | `[7:0]` | Same as `MTS PHASE_H` |
| `0x0E` | BASE | `[5:0]` | Instruction base |
| `0x0F` | BOUND | `[5:0]` | Program length in words; **0 means 64** (full IMEM) |
| `0x10` | EV0_CFG | `[3:0]` kind, `[5:4]` pin, `[7:6]` qual | |
| `0x11` | EV0_TRAP | `[0]` trap en, `[6:1]` vector, `[7]` **LATCHED** (0=PULSE) | Edge modes only; ignored for level/host |
| `0x12`–`0x17` | EV1–EV3 | same as EV0 | |
| `0x18` | GLITCH | `[3:0]` | Per-LP enable for 3-sample majority filter (after the 2-flop sync) |
| `0x19`–`0x1F` | — | — | Reserved |

**Event kind codes:** `0` level-low, `1` level-high, `2` edge-rise, `3` edge-fall,
`4` qual-fall-while-high, `5` qual-rise-while-high, `6` host-data, `7` host-space.

#### Dual-map and sticky errors

Two logical pins → one physical: **lower LP index wins**; sticky `ERR.MAP`
(bit 4). Config violations (write while enabled): sticky `ERR.CFG` (bit 5).
Bits: `MISS=0`, `UNDER=1`, `OVERRUN=2`, `ARB=3`, `MAP=4`, `CFG=5`.
Write-1-to-clear via `MTS ERR`.

#### ISS / RTL helper

`tick.cfg` packs/unpacks this map; `Machine.apply_cfg_bytes` / `configure()`
(dict convenience) keep ISS and RTL on identical bytes.

---

## 3. Instruction set (11 of 16 opcodes)

*(Superseded by v1.0.)*

| Op | Syntax | Effect |
|---|---|---|
| SET | `SET[.T][.E] mask, val` | Drive logical pins. `.E` sets output-enables instead. `.T` = at the next free tick. Open-drain pins treat 0 as drive-low and 1 as release |
| IN | `IN[.T] lp` | C := pin value. `.T` samples at its tick (blocks until then) |
| WAIT | `WAIT evmask[, tc]` | Block until any selected event (EV0–3, TICK); EVF records which. With TICK it's a queue entry (rule 6). An empty mask means sleep until a trap |
| JMP | `JMP cond, addr` | Conditional jump (see §3.1) |
| LDI | `LDI rd, imm8` | Load immediate |
| ALU | `ALU fn rd, rs` | MOV, ADD, SUB, AND, OR, XOR, CMP, SHR; flags per §3.0 |
| XFER | `XFER [rs,] n, mode` | Post a bit-engine job: `out` and `both` 1–8 bits (from rs), `in` 1–16 bits. One bit per tick (two with the engine clock on), entirely in hardware |
| PULL | `PULL[.NB] rd` | Read from the host FIFO; sets LAST/CMD. `.NB` applies the empty-FIFO policy instead of blocking |
| PUSH | `PUSH rs, tag` | Write to the host FIFO. Tags: DATA, EOF, ERR, EVT |
| MFS | `MFS rd, spr` | Read a special register (see §3.2). `MFS rd, RX` always sets `C := result[8]` (0 for jobs of 8 bits or fewer) and `Z := (rd == 0)` |
| MTS | `MTS spr, rs` | Write a special register (see §3.2) |

**WAIT timer-control field (`tc`):**

| Value | Name | Meaning | With TICK in mask |
|---|---|---|---|
| 00 | (none) | Timer untouched | Legal: the wait entry takes the next free tick |
| 01 | `rearm` | Timer stopped at entry; re-armed at the event | **Illegal** |
| 10 | `stop` | Timer stopped at exit | Legal: typical end of a frame |
| 11 | `idle` | Timer stopped at entry | **Illegal** |

### 3.1 Jump conditions (4 bits)

*(Superseded by v1.0.)*

| Code | Name | Meaning |
|---|---|---|
| 0 | AL | Always |
| 1 | Z | Zero |
| 2 | NZ | Not zero |
| 3 | C | Carry / last bit set |
| 4 | NC | Carry / last bit clear |
| 5 | `r1--` | Decrement r1; jump if it was non-zero (loop) |
| 6–9 | E0–E3 | Event n was recorded by the last WAIT |
| 10 | TK | The tick ended the last WAIT (timeout) |
| 11 | LAST | Last PULL carried the host LAST flag |
| 12 | CMD | Last PULL was a command byte |
| 13 | HE | Host FIFO empty (non-blocking check) |
| 14 | ERR | Any sticky error |
| 15 | ARB | Sticky `ERR.ARB` is set (see sticky errors below) |

**Flag visibility to `JMP`:** a `JMP` reads the architectural flags as they stand at
issue time. Flags written by a prior instruction (ALU, LDI, IN, PULL, MFS, …)
are visible on the **next** issued instruction (next cycle when the context is
not stalled). When a wait completes in the same cycle — `IN.T` sample, tick-`WAIT`,
or a soft host-data `WAIT` — the ISS applies that completion **before** issuing
the next instruction; so a `JMP` that issues in that same cycle sees the updated
`Z`/`C`/`EVF`. (The RTL mirrors this by feeding `JMP` from the same-cycle
`z_d`/`c_d`/`evf_d` update path.) The same rule covers sticky `MISS`: a timer tick
with an empty timed queue sets `MISS` before issue, so `JMP ERR` in that cycle
takes. Soft host-data wake-ups must not clear a `MFS RX` / `PULL` block.

### 3.0 ALU flags

| Fn | Writes `rd` | Z | C |
|---|---|---|---|
| MOV | yes | `rd == 0` | **cleared** |
| ADD | yes | `rd == 0` | unsigned carry out |
| SUB | yes | `rd == 0` | **borrow** (`rd_old < rs`) |
| AND / OR / XOR | yes | `rd == 0` | **cleared** |
| CMP | **no** | `(rd − rs) & 0xFF == 0` | **borrow** (`rd < rs`) |
| SHR | yes | `rd == 0` | bit shifted out (old LSB) |

### Sticky errors (detail)

| Bit | Name | Set when |
|---|---|---|
| 0 | MISS | Timed queue miss (policy FLAG) |
| 1 | UNDER | `PULL.NB` on an empty host FIFO |
| 2 | OVERRUN | A second XFER result completes while the previous is still unread (`MFS RX` has not taken it) |
| 3 | ARB | During `XFER both` on an **open-drain** DOUT pin: engine drives 1 but the synchronised pin read-back is 0 (same sample path / read-back latency as `IN`) |
| 4 | MAP | Dual logical→physical pin map |
| 5 | CFG | Config write while the context is enabled (or clock-pin mismatch) |

`JMP ERR` takes iff any sticky bit is set. `MTS ERR` is write-1-to-clear (only bits written as 1 clear).

### 3.2 Special registers (4 bits)

*(Superseded by v1.0.)*

| Code | Name | Access | Meaning |
|---|---|---|---|
| 0 | RX | R | Low byte of the last completed engine result; blocks until one is available; sets C := bit 8 |
| 1 | RXH | R | High bits of the same result (n > 8) |
| 2 | TIME_L | R | Cycles since last re-arm, low byte (reading latches TIME_H) |
| 3 | TIME_H | R | High byte of the latched value |
| 4 | EVF | R | Events recorded by the last WAIT |
| 5 | ERR | R/W | Sticky errors (MISS, UNDER, OVERRUN, ARB, MAP, CFG); write 1 to clear |
| 6–8 | PER_L/M/H | W | Tick period, 20.4 fixed point (alias of the config-map PER bytes) |
| 9–10 | PHASE_L/H | W | Offset of tick 0 after a re-arm (alias of the config-map PHASE bytes) |
| 11 | ECFG | R/W | **Alias of the engine fields in the configuration map** (see below) |
| 12 | PC | R/W | Write = computed jump (host command dispatch) |
| 13 | ID | R | Version, instruction-memory size, context count |
| 14 | EVCLR | R/W | R: latched-edge pending flags `[3:0]` = EV0–EV3. W: write 1 to clear pending |
| 15 | — | — | Reserved |

**ECFG layout (SPR 11)** — same storage as config `ENGINE` / `CLKCFG`, not a copy:

| Bit | Field | Config map home |
|---|---|---|
| 0 | `MSB_FIRST` | `ENGINE[6]` |
| 1 | `CLK_EN` | `ENGINE[7]` |
| 2 | `CPHA` | `CLKCFG[1]` |
| 3 | `CPOL` | `CLKCFG[0]` |
| 4–7 | reserved (line coding) | read 0; writes ignored |

`MTS ECFG` writes those fields; `MFS ECFG` and a host config readback see the same values. **Bit order (`MSB_FIRST`) is captured per job when the XFER is posted.** Clock fields (`CLK_EN`/`CPOL`/`CPHA`) take effect as the ISS applies them; changing them while jobs are queued is **not** something programs should rely on.

### 3.3 Encoding

*(Superseded by v1.0.)*

Every instruction fits in 16 bits with spare bits left. Unchanged from v0.1.

```
SET   0000 T E mmmm vvvv --
IN    0001 T - ll ----------
WAIT  0010 tt eeeee ------
JMP   0011 cccc aaaaaa --
LDI   0100 dd -- iiiiiiii
ALU   0101 fff dd ss -----
XFER  0110 ss nnnn mm ----
PULL  0111 dd b ---------
PUSH  1000 ss gg --------
MFS   1001 dd rrrr ------
MTS   1010 ss rrrr ------
1011–1111  reserved: CRC/LFSR, capture, ALU-immediate
```

### 3.4 Timeline tags → instructions

| Tag | Instruction |
|---|---|
| pin | `SET` |
| read | `IN`, `XFER in` |
| wait | `WAIT` |
| time | `.T` forms, `PER`/`PHASE`, `TIME` |
| host | `PULL`, `PUSH` |
| shift | `XFER` |
| count | `XFER n`, `r1--` |
| jump / branch | `JMP`, `MTS PC` |

### 3.5 Dropped from PIO, and why

- **Per-instruction delay and side-set:** time comes only from ticks.
- **Clock divider:** instructions always run at full rate.
- **Autopull and `OUT EXEC`:** replaced by explicit byte jobs, plus CMD flags with
  computed jumps.
- **32-bit registers:** replaced by 8-bit ones.

---

## 4. Engine clock generation — **approved**

**Why:** a controller has to *produce* the clock, and v0.1 had no way to do it.
The engine drove only one data pin, so the SPI and I2C controller programs never
toggled a clock.

**Configuration fields** live in the configuration register map (`ENGINE`,
`CLKCFG`, pin roles). **`ECFG` (SPR 11) is an alias of those engine fields**
(`MSB_FIRST`, `CLK_EN`, `CPHA`, `CPOL`) — same principle as `PER`/`PHASE`.
`CLK_LP`, `DOUT_LP`, and `DIN_LP` are config-map only (not in the ECFG nibble).

**Behaviour:** with `CLK_EN` set, **each XFER bit takes two ticks**, a leading
and a trailing one. `PER` is therefore half a bit period (bit rate =
f_clk / (2 · PER); e.g. `PER=2` → f_clk/4 → 12.5 MHz @ 50 MHz, 9 MHz @ 36 MHz).

| | Leading tick | Trailing tick |
|---|---|---|
| CPHA = 0 | Clock to active level; **sample** DIN | Clock to idle; **drive** the next DOUT bit |
| CPHA = 1 | Clock to active level; **drive** DOUT | Clock to idle; **sample** DIN |

- **CPHA = 0:** the first data bit is driven when the job **starts** (becomes
  active — posted into an empty active slot, or promoted from pending), before
  the first leading edge (at least half a period of setup when the timer runs).
  Posting into the pending slot while another XFER is active must **not** drive.
- **Controller:** tick source = timer; the engine drives `CLK_LP`.
- **Target:** tick source = pin-edge on the effective tick pin (`CLK_LP` when
  `CLK_EN`); **both** edges are ticks; the engine does not drive the clock.
  Same sample/drive split as the controller.
- **Illegal when `CLK_EN`:** `DOUT_LP` or `DIN_LP` must not equal `CLK_LP`.
  With CPHA=0 the first-bit / trailing drive on DOUT shares the tick pin and
  feeds back through the input sync, desynchronizing pin-edge ticks (and can
  corrupt samples on DIN). Controllers that drive `CLK_LP` separately are fine;
  targets must map data and clock to different logical pins.
- **Single-edge mode** (`CLK_EN=0`, pin-edge ticks on rise *or* fall only) is
  **not suitable for SPI or I2C targets**: drive and sample happen on the same
  edge, so open-drain / MISO updates race the sample and can look like STOP or
  corrupt data. Use the engine clock for those protocols.
- **I2C SCL-release wait** (controller OD clock: wait until SCL reads back high
  before the next half-period, re-arm from the observed edge): **deferred**.
  Controllers without it still work with targets that never stretch.
- **START/STOP** are `SET.T` sequences on the timer, never untimed `SET`.

---

## 5. Hand-assembled examples

### 5.1 UART TX (8N1) — 9 instructions

Setup: LP0 = TX (push-pull, idle 1). Engine: DOUT = LP0, LSB first, clock off.
Tick = timer, `PER` = f_clk / baud (e.g. 434.0 for 115200 at 50 MHz;
≈ 313 for 115200 at 36 MHz).
EV0 = host data available.

```
idle:  WAIT   ev0              ; timer stopped: waiting is normal
       PULL   r0
frame: SET.T  tx=0             ; starts the timer: tick k = start bit
       XFER   r0, 8, out       ; ticks k+1..k+8 = data bits
       SET.T  tx=1             ; tick k+9 = stop bit (queued behind the XFER)
       JMP    HE, done
       PULL   r0               ; next byte, fetched during the stop bit
       JMP    frame            ; next start bit on tick k+10: back-to-back frames
done:  WAIT   tick, stop       ; consumes tick k+10 (end of stop bit): no MISS
       JMP    idle
```

### 5.2 UART RX (8N1) — 13 instructions

Setup: LP0 = RX (input, 3-sample filter). Engine: DOUT_LP = LP0 (`XFER in`
samples DOUT_LP), LSB first. EV0 = RX
falling edge (**LATCHED**); EV1 = RX high. `PHASE` = `PER`/2, so tick 0 falls in
the middle of the start bit. Received bits are right-aligned in arrival order
(SR[7:0] = data, SR[8] = stop). Clear EV0 pending after each frame so mid-frame
falls (and a start edge that arrived during the XFER) are not mistaken for the
next start, and a stale pending edge is not reused.

```
start: WAIT   ev0, rearm       ; timer stopped while waiting, re-armed at the edge
       IN.T   rx               ; tick 0: is the line still low?
       JMP    C, start         ; no → a glitch, not a start bit
       XFER   9, in            ; ticks 1–9: 8 data bits + stop bit
       LDI    r1, 0x01
       MTS    EVCLR, r1        ; drop EV0 pending (caught start or stale)
       MFS    r0, RX           ; data byte; C := stop bit (always)
       JMP    NC, ferr
       PUSH   r0, DATA
       JMP    start
ferr:  PUSH   r0, ERR          ; framing error or break, tagged for the host
       WAIT   ev1, idle        ; wait for the line to go idle, with the timer stopped
       JMP    start
```

### 5.3 SPI target (mode 0) — 11 instructions

Setup: tick source = SCLK (both edges, §4); CPOL = 0, CPHA = 0. DOUT = LP0 (MISO,
push-pull, OE off at idle), DIN = LP1 (MOSI), MSB first. EV0 = CS falls. EV1 = CS
rises, configured as a trap to `desel`. Empty-FIFO policy: send default 0xFF.

```
idle:  WAIT    ev0
       SET.E   miso=on
       PULL.NB r0
       XFER    r0, 8, both     ; bit 7 driven when this job becomes active (CPHA 0)
loop:  PULL.NB r0              ; reply byte prepared one byte ahead
       XFER    r0, 8, both     ; queued: no gap at the byte boundary
       MFS     r1, RX          ; byte just received from the controller
       PUSH    r1, DATA
       JMP     loop
desel: SET.E   miso=off        ; trap on CS rise: queue cancelled
       PUSH    r1, EOF         ; tag carries the event; data ignored
       JMP     idle
```

- Software works per byte, not per bit: a 5-instruction loop against 80 cycles
  per byte at f_clk/10 SCLK (5 MHz @ 50 MHz; 3.6 MHz @ 36 MHz).
- Maximum SCLK with MISO is **f_clk/8** (host-link / target guarantee; see
  Electrical and timing and README Timing). RTL sim may pass tighter periods;
  that is not a silicon timing guarantee.

### 5.4 I2C target — sketch (the shipped program in `sw/programs/i2c_target.asm` is ISS-tested)

Setup: tick source = SCL (both edges, §4). SDA = open-drain DOUT/DIN; ARB
available. EV0 = START (qualified edge), EV1 = STOP, both usable as traps.
Miss policy = stretch.

```
idle:  WAIT   ev0              ; START
       XFER   8, in            ; address byte
       MFS    r0, RX
       ALU    MOV r3, r0       ; keep R/W (bit 0) BEFORE masking
       LDI    r1, 0xFE
       ALU    AND r0, r1
       LDI    r1, ADDR<<1
       ALU    CMP r0, r1
       JMP    NZ, nack
       LDI    r2, 0x00         ; ACK = drive 0 (always initialised)
       XFER   r2, 1, out
       LDI    r1, 0x01
       ALU    AND r3, r1
       JMP    NZ, do_read
       ; write: receive bytes, ACK each, push to host ...
do_read:
       PULL.NB r0              ; stretch policy holds SCL low if the host is late
       XFER   r0, 8, out
       ; read controller's ACK/NACK, repeat or wait for STOP ...
nack:  ...
```

- Bugs to avoid (fixed in the shipped program): R/W was
  masked away before it was tested, and the ACK register was uninitialised.
- An ALU-immediate form (a reserved opcode) would save about 3 instructions.

### 5.5 WS2812 (generality check)

Three ticks per bit at `PER` ≈ 0.4 µs (20 cycles at 50 MHz; ≈ 14 at 36 MHz): 0 = `H L L`,
1 = `H H L`. Time comes from ticks, not from padding instructions. With instruction padding, `MOV` padding made 0 and 1 look identical, which is exactly the PIO
pattern ticks make ineffective.

---

## 6. Against the weakness tracker

| # | PIO weakness | Mechanism here |
|---|---|---|
| 1 | Divider welds bit timing and reaction speed together | Ticks come from `PER`, while instructions run at full rate. Jitter is still ±1 cycle for fractional periods |
| 2 | Timing by counting instructions and padding paths | Timed operations land on their tick, whatever path the program took |
| 3 | The program cannot read the time | `MFS TIME`. An autobaud demo writes `PER` from a measured start bit |
| 4 | Nothing protocol-aware | The bit engine handles bits (and clocks, §4); line coding in `ECFG` and CRC in a reserved opcode are deferred |
| 5 | Complex protocols consume state machines and slots | UART TX 9, UART RX 13, SPI target 11 of 64 slots, with error reporting and streaming |
| 6 | Pin windows only | Each logical pin maps independently to any physical pin; engine pins selectable |
| 7 | Silent underflow stall | Running timer = strict region; `MISS` plus a per-context policy |
| 8 | One condition, no timeout | 5-bit event mask with TICK as the timeout; EVF says which event ended the wait |
| 9 | Only one branchable pin | `IN` + `JMP C` works for any pin |
| 10 | Read-back latency undefined | Defined as 3 cycles |
| 11 | No data path between state machines | **Still open** |
| 12 | Error recovery needs the CPU | Traps, plus error-tagged words pushed to the host |

--- 

## 7. Properties

| Property | Status (30 Sep, as reported; to be independently re-run) |
|---|---|
| Queue invariant: pending full ⇒ active full | **Proved** in SymbiYosys (k-induction); fails before the queue-ordering fix (commit `69c7e27^`), as it should |
| The k-th timed operation executes on the k-th tick, with its pin change exactly L cycles later, for any instructions in between (**headline**) | ISS-tested (padding and branching sweeps); ISS and RTL agree on the padding sweep |
| While the timer runs, consecutive ticks are ⌊PER⌋ or ⌈PER⌉ apart; over N ticks the total is N·PER ± 1 | ISS-tested (integer PER); formal to do |
| `MISS` rises if and only if a tick passes with nothing active while the timer runs | ISS-tested; formal to do |
| Within a fixed number of cycles after a trap: PC = vector, queue empty, pins idle | ISS-tested; RTL has no traps yet |
| No physical pin ever has two drivers | To do |

---

## 8. Area

| Item | Cells |
|---|---|
| Measured: current RTL (one context, subset of the ISA, flip-flop instruction memory), generic Yosys cells | 6,466 |
| v0.1 estimate for the full design (2 contexts, host link) | ~10–13k |
| Budget on 6x4 | ~25k |

Generic Yosys cells are not IHP cells; re-measure after mapping to the IHP
library and after the second context is added.

## 9. Open questions and known limitations

### Open (to decide before the ISA freeze)

1. **`TIME` width.** `TIME` is 16 bits, which covers 1.3 ms at 50 MHz. That is
   too short to measure bit times below about 800 baud (e.g. for autobaud).
   Options: add a prescaler, widen the counter, or document the limit.
2. **Second-context address range.** The configuration addresses of context 1
   (`0x30`–`0x4F`) are reserved because only one context is built. Define what
   they do: read as 0 and ignore writes (proposed), or reject writes with
   `ERR.CFG`. The hardware should not keep storage for them.

### Known limitations

- **One program context.** The ISA reserves room for a second context; this
  chip implements one.
- **Replies that depend on the byte just received** (e.g. an SPI register read
  where the address and the data are in consecutive bytes) can't be computed in
  time at full SCLK speed: at `f_clk/8` there are only about 4 cycles between
  the last bit in and the first bit out. Such protocols need a dummy byte
  between address and data, or a slower clock.
- **No hardware capture mode.** Capturing edges is a plain program
  (`WAIT` edge → `MFS TIME` → `PUSH`), so the maximum capture rate is limited by
  the instructions per edge.
- **No wait-for-SCL-release in the engine clock.** An I2C target stretches the
  clock through the MISS stretch policy instead.
- **No Manchester mode.** 10BASE-T and similar line codes are not supported.
- **Clock.** 50 MHz at nominal conditions; about 36 MHz guaranteed at the
  worst-case corner (1.08 V, 125 °C). All protocol rates scale with `f_clk`.
- **Not verified:** JTAG and PS/2 programs. The result latch and the four
  logical pins per context are sufficient for UART, SPI, I2C and WS2812.

### Resolved

- **Engine clock:** two ticks per bit, CPOL/CPHA in the configuration map and
  the `ECFG` alias. With CPHA = 0 the first bit is driven when the transfer
  becomes active.
- **`IN.T`:** an internal 1-bit `XFER in` that does not change the result latch.
- **Result latch:** one latch plus an overrun flag (`ERR.OVERRUN`, `JMP ERR`).
- **Pins per context:** four logical pins, each mapped to any of the eight
  `uio` pins.
