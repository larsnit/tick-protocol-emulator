; JTAG controller (the debug probe). One thread, all four of its pins.
; LP0 TDI, LP1 TDO, LP2 TCK, LP3 TMS. TDI and TMS change while TCK is low, TDO
; is read on the TCK rise, LSB first. TCK stops low whenever the host is late.
;   from the host:
;     CMD 0x01..0x7F   TMS walk: the bits below the highest 1, LSB first
;                      (0x5F = 1 1 1 1 1 0: reset, then Run-Test/Idle)
;     CMD 0x80 | n-1   the next LAST byte has only n bits (1..8)
;     data byte        shift 8 bits with TMS = 0
;     data byte, LAST  shift 8 (or n) bits, TMS = 1 on the final one (Exit1)
;   to the host: DATA = 8 bits of TDO; EOF = TDO of the LAST byte, in the top
;                n bits of the byte
; Full bytes run in the bit engine without gaps; the LAST byte and TMS walks go
; bit by bit.
;@ {"defaults": {"per": 5.0, "smp_dly": 0},
;@  "pins": [{"mode": "PP", "idle": 1}, {"mode": "IN", "idle": 1},
;@           {"mode": "PP", "idle": 0}, {"mode": "PP", "idle": 1}],
;@  "dout_lp": 0, "din_lp": 1, "clk_lp": 2, "msb_first": false, "clk_en": true,
;@  "cpol": 0, "cpha": 0, "smp_dly": "smp_dly",
;@  "tick_source": "TIMER", "per": "per", "phase": 0,
;@  "miss_policy": "FLAG"}

start: LDI     r3, 7            ; bits in the LAST byte, minus one
idle:  PULL    r0               ; the timer is stopped here
disp:  JMP     CMD, cmd
       JMP     LAST, last
       XFER    r0, 8, both
more:  JMP     HE, dry
       PULL    r0
       JMP     CMD, brk
       JMP     LAST, brk
       XFER    r0, 8, both      ; queued behind the running byte: no gap
       MFS     r1, RX
       PUSH    r1, DATA
       JMP     more
brk:   WAIT    tick, stop       ; half a period after the last TCK fall
       MFS     r1, RX
       PUSH    r1, DATA
       JMP     disp
dry:   WAIT    tick, stop
       MFS     r1, RX
       PUSH    r1, DATA
       JMP     idle

last:  ALU MOV r1, r3
lbit:  CMPI    r1, 0
       JMP     NZ, lgo
       SET     lp3=1            ; TCK is low: TMS = 1 for the final bit
lgo:   XFER    r0, 1, both
       WAIT    tick, stop
       MFS     r3, RX           ; Z = TDO is 0
       JMP     Z, l0
       ALU SHR r2, r2
       XORI    r2, 0x80
       JMP     lnx
l0:    ALU SHR r2, r2
lnx:   ALU SHR r0, r0
       JMP     r1--, lbit
       PUSH    r2, EOF
       JMP     start

cmd:   CMPI    r0, 0x80         ; C = below 0x80
       JMP     C, walk
       ANDI    r0, 7
       ALU MOV r3, r0
       JMP     idle
walk:  ALU SHR r0, r0           ; C = next TMS bit
       JMP     Z, idle          ; that was the marker bit
       JMP     C, w1
       SET     lp3=0
       JMP     wclk
w1:    SET     lp3=1
wclk:  SET.T   lp2=1
       SET.T   lp2=0
       WAIT    tick, stop
       JMP     walk
