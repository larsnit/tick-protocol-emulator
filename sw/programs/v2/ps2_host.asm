; PS/2 host (the PC side): receives scan codes from a keyboard or mouse and
; sends commands to it, on one thread. The device always makes the clock; the
; host may only hold CLK low (inhibit) or ask to send (DATA low, CLK released).
; Every bit is one WAIT for a CLK fall with a timeout of one timer period, so a
; device that stops in the middle of a frame is reported, not waited for.
;   to the host:   DATA = good byte, ERR = parity / stop / timeout,
;                  EVT = command byte acknowledged by the device
;   from the host: each byte is one command sent to the device
; "f" is the chip clock. One period (us) is both the inhibit time (>= 100 us)
; and the bit timeout (a legal bit is 60..100 us).
; LP0 DATA, LP1 CLK (open-drain, external pull-ups). EV0 = CLK falls (latched),
; EV1 = host data.
;@ {"defaults": {"data_pad": 0, "clk_pad": 1, "tick_us": 120},
;@  "pins": [{"mode": "OD", "idle": 1, "glitch_filter": true, "physical": "data_pad"},
;@           {"mode": "OD", "idle": 1, "glitch_filter": true, "physical": "clk_pad"},
;@           {"mode": "IN", "idle": 1, "physical": "data_pad"},
;@           {"mode": "IN", "idle": 1, "physical": "clk_pad"}],
;@  "dout_lp": 0, "din_lp": 2, "clk_lp": 1, "msb_first": false, "clk_en": false,
;@  "tick_source": "TIMER", "per": "f * tick_us / 1e6", "phase": 0,
;@  "events": [{"kind": 3, "pin": 1, "latched": true}, {"kind": 6}],
;@  "miss_policy": "FLAG"}

idle:  WAIT    ev0|ev1, idle    ; a start bit, or a command to send
       JMP     E0, rx
       JMP     tx

; ---- device to host: start 0, d0..d7, odd parity, stop 1, read on CLK falls
rx:    IN      lp0
       JMP     C, idle          ; no start bit: a glitch
       LDI     r3, 0            ; number of ones
       LDI     r1, 7
rbit:  WAIT    ev0|tick, stop
       JMP     TK, bad
       ALU SHR r0, r0
       IN      lp0
       JMP     NC, rz
       XORI    r0, 0x80
       ADDI    r3, 1
rz:    JMP     r1--, rbit
       WAIT    ev0|tick, stop   ; parity
       JMP     TK, bad
       IN      lp0
       JMP     NC, rstop
       ADDI    r3, 1
rstop: WAIT    ev0|tick, stop
       JMP     TK, bad
       IN      lp0
       JMP     NC, bad          ; stop bit must be 1
       ANDI    r3, 1
       JMP     Z, bad           ; odd parity
       PUSH    r0, DATA
       JMP     idle
bad:   SET     lp0=1,lp1=1      ; release both lines
       PUSH    r0, ERR
       JMP     idle

; ---- host to device
tx:    PULL    r0
       SET     lp1=0            ; inhibit for one period
       WAIT    tick, stop
       SET     lp0=0            ; request to send; this is also the start bit
       LDI     r2, 1
       MTS     EVCLR, r2        ; forget the CLK fall we made ourselves
       SET     lp1=1
       LDI     r1, 130          ; the device may take 15 ms to start clocking
tw:    WAIT    ev0|tick, stop
       JMP     E0, tgo
       JMP     r1--, tw
       JMP     bad
tgo:   LDI     r1, 7
       LDI     r3, 1            ; odd parity bit
tbit:  ALU SHR r0, r0           ; the device reads while CLK is high, so DATA
       JMP     C, t1            ; changes right after each fall
       SET     lp0=0
       JMP     tn
t1:    SET     lp0=1
       XORI    r3, 1
tn:    WAIT    ev0|tick, stop
       JMP     TK, bad
       JMP     r1--, tbit
       CMPI    r3, 0            ; parity
       JMP     Z, tp
       SET     lp0=1
tp0:   WAIT    ev0|tick, stop
       JMP     TK, bad
       SET     lp0=1            ; stop bit: release DATA
       WAIT    ev0|tick, stop
       JMP     TK, bad
       IN      lp0              ; the device pulls DATA low to acknowledge
       JMP     C, bad
       PUSH    r0, EVT
rel:   IN      lp1              ; let the device finish its last clock, or the next
       JMP     NC, rel          ; command's inhibit would be cut short
       IN      lp0
       JMP     NC, rel
       JMP     idle
tp:    SET     lp0=0
       JMP     tp0
