; I2C controller, write or read, with STOP (v2 reference 3.3). Host: first
; byte = address<<1 | R/W; write: data bytes, LAST on the final one; read: one
; dummy byte per byte wanted, LAST on the final one.
; Port note (finding I1): DIN is LP2, an input on the SDA pad (ENG-09).
; Port fix (finding I3): the read loop discards each ACK/NACK job's result;
; the reference left them in RX, so every pushed byte was one result behind.
; Port fix (finding I4): ARB is checked before the ACK test, and also after
; each data byte; the reference sent a STOP into the winner's transfer.
; Fix (review D1): after a NACK the rest of the host's transfer (up to LAST) is
; drained and the refused byte is pushed as ERR before the STOP; the reference
; sent the leftover bytes as the next transfer's address.
; Fix (review D2): after lost arbitration the program drains the host's bytes,
; waits for the winner's STOP (EV1, not latched), clears ARB and goes back to
; idle; the reference slept for ever (WAIT 0, idle).
; Events: EV0 = host data, EV1 = STOP (SDA rises while SCL is high).
;@ {"defaults": {"sda_pad": 0, "scl_pad": 1, "per": 66.0},
;@  "pins": [{"mode": "OD", "idle": 1, "physical": "sda_pad"},
;@           {"mode": "OD", "idle": 1, "physical": "scl_pad"},
;@           {"mode": "IN", "idle": 1, "physical": "sda_pad"},
;@           {"mode": "IN", "idle": 1, "physical": "sda_pad"}],
;@  "dout_lp": 0, "din_lp": 2, "clk_lp": 1, "msb_first": true, "clk_en": true,
;@  "cpol": 1, "cpha": 1, "clk_follow": 1, "drv_dly": 15,
;@  "tick_source": "TIMER", "per": "per", "phase": 0,
;@  "events": [{"kind": 6}, {"kind": 5, "pin": 2, "qual_pin": 1}],
;@  "miss_policy": "FLAG"}

; I2C controller, write or read, with STOP
idle:  WAIT    ev0
       PULL    r0
       SET.T   sda=0            ; START: SDA falls while SCL is high (starts the timer)
       SET.T   scl=0
       XFER    r0, 8, both      ; address; ARB checked on each released bit
       XFER    1, in            ; ACK slot, SDA released (P5)
       MFS     r1, RX           ; address as read back (discard)
       MFS     r1, RX           ; Z = ACK
       JMP     ARB, lost        ; I4: arbitration first (a loser must not send STOP)
       JMP     NZ, nak          ; nobody answered
       ANDI    r0, 0x01
       JMP     NZ, rd
wr:    PULL    r0
       XFER    r0, 8, both
       XFER    1, in
       MFS     r1, RX
       MFS     r1, RX
       JMP     ARB, lost        ; I4: arbitration can be lost on data bytes too
       JMP     NZ, nak          ; target refused the byte
       JMP     LAST, stop
       JMP     wr
rd:    PULL    r2               ; one host byte per byte to read
       XFER    8, in
       MFS     r0, RX
       PUSH    r0, DATA
       LDI     r1, 0            ; ACK: more to come
       JMP     LAST, nack
       XFER    r1, 1, out
       MFS     r2, RX           ; I3: the ACK job's result (discard, keeps RX in step)
       JMP     rd
nack:  LDI     r1, 1            ; NACK the last byte (I10)
       XFER    r1, 1, out
       MFS     r2, RX           ; I3: the NACK job's result (discard)
stop:  SET.T   scl=0            ; SCL rests HIGH after a byte: pull it low first
       SET.T   sda=0
       SET.T   scl=1            ; with CLK_FOLLOW: waits until SCL is really high
       SET.T   sda=1            ; SDA rises while SCL high = STOP
       WAIT    tick, stop
       JMP     idle
nak:   JMP     LAST, nakx       ; D1: drain the rest of this transfer
       PULL    r2
       JMP     nak
nakx:  PUSH    r0, ERR          ; the refused byte (address or data)
       JMP     stop
lost:  SET     sda=1            ; arbitration lost: release at once (P6 does it in the lane)
       PUSH    r0, ERR          ; the byte that lost
ldr:   JMP     LAST, lwt        ; D2: drain the rest of this transfer
       PULL    r2
       JMP     ldr
lwt:   WAIT    ev1, idle        ; timer off; wait for the winner's STOP
       LDI     r1, 0x08
       MTS     ERR, r1          ; clear ARB
       JMP     idle
