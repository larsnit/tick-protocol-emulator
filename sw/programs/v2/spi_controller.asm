; SPI controller (v2 reference program 3.2). Host pushes the bytes to send,
; LAST on the final one; every reply byte is pushed back with tag DATA.
; Reference: mode 0, PER 2 (f/4), SMP_DLY "per the table below" (no table in
; the reference: the tests pass smp_dly; see G0-5 report). cpol/cpha are
; parameters so the same program runs in all four modes (PERF-02).
;@ {"defaults": {"cpol": 0, "cpha": 0, "per": 2.0, "smp_dly": 0},
;@  "pins": [{"mode": "PP", "idle": 0}, {"mode": "IN", "idle": 1},
;@           {"mode": "PP", "idle": "cpol"}, {"mode": "PP", "idle": 1}],
;@  "dout_lp": 0, "din_lp": 1, "clk_lp": 2, "msb_first": true, "clk_en": true,
;@  "cpol": "cpol", "cpha": "cpha", "smp_dly": "smp_dly",
;@  "tick_source": "TIMER", "per": "per", "phase": 0,
;@  "events": [{"kind": 6}],
;@  "miss_policy": "FLAG"}

idle:  WAIT    ev0
       SET     cs=0             ; untimed: CS falls at once
       PULL    r0
       XFER    r0, 8, both      ; bit 7 on MOSI when the job becomes active (CPHA 0)
       JMP     LAST, last
loop:  PULL    r0               ; next byte, while this one shifts
       XFER    r0, 8, both      ; queued: no gap between bytes
       MFS     r1, RX           ; reply to the previous byte
       PUSH    r1, DATA
       JMP     LAST, last
       JMP     loop
last:  MFS     r1, RX
       PUSH    r1, DATA
       WAIT    tick, stop       ; half a period of CS hold, then stop the timer
       SET     cs=1
       JMP     idle
