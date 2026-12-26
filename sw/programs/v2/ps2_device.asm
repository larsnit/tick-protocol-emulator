; PS/2 device (the keyboard or mouse side). Makes the clock: 4 ticks per bit,
; "quarter_us" each (20 us -> 80 us per bit, 12.5 kHz; legal 10..16.7 kHz).
; DATA changes one quarter after CLK rises and one quarter before it falls.
;   from the host: scan codes to send
;   to the host:   DATA = command byte received, ERR = received with bad parity
;                  or stop bit, EVT = scan code sent
; If the PC holds CLK low before the end of a frame, the frame is given up and
; the same byte is sent again when the bus is free.
; LP0 DATA, LP1 CLK (open-drain). EV0 = DATA low (the PC asks to send),
; EV1 = host data.
;@ {"defaults": {"data_pad": 4, "clk_pad": 5, "quarter_us": 20},
;@  "pins": [{"mode": "OD", "idle": 1, "glitch_filter": true, "physical": "data_pad"},
;@           {"mode": "OD", "idle": 1, "glitch_filter": true, "physical": "clk_pad"},
;@           {"mode": "IN", "idle": 1, "physical": "data_pad"},
;@           {"mode": "IN", "idle": 1, "physical": "clk_pad"}],
;@  "dout_lp": 0, "din_lp": 2, "clk_lp": 1, "msb_first": false, "clk_en": false,
;@  "tick_source": "TIMER", "per": "f * quarter_us / 1e6", "phase": 0,
;@  "events": [{"kind": 0, "pin": 0}, {"kind": 6}],
;@  "miss_policy": "FLAG"}

idle:  WAIT    ev0|ev1, idle
       IN      lp1
       JMP     NC, idle         ; CLK held low: inhibited
       JMP     E0, rx
       PULL    r0
; ---- send r0: r2 = ones so far, r1 = bits left; the frame is start, 8 data,
; parity, stop
send:  LDI     r1, 3            ; the bus must be free for a while (50 us) first
free:  WAIT    tick, stop
       IN      lp1
       JMP     NC, send
       IN      lp0
       JMP     NC, rxs          ; the PC wants to talk first
       JMP     r1--, free
       ALU MOV r3, r0           ; r0 is kept for a retry
       LDI     r2, 1
       SET.T   lp0=0            ; start bit
       SET.T   lp1=0
       WAIT    tick
       SET.T   lp1=1
       LDI     r1, 8            ; 8 data bits, then parity
sbit:  IN.T    lp1              ; CLK must be high again, else the PC inhibits
       JMP     NC, abort
       CMPI    r1, 0
       JMP     NZ, sdat
       ALU MOV r3, r2           ; bit 0 = odd parity
sdat:  ALU SHR r3, r3
       JMP     C, s1
       SET     lp0=0
       JMP     sclk
s1:    SET     lp0=1
       XORI    r2, 1
sclk:  SET.T   lp1=0
       WAIT    tick
       SET.T   lp1=1
       JMP     r1--, sbit
       IN.T    lp1
       JMP     NC, abort
       SET     lp0=1            ; stop bit
       SET.T   lp1=0
       WAIT    tick
       SET.T   lp1=1
       WAIT    tick, stop
       PUSH    r0, EVT
       JMP     idle
abort: SET     lp0=1,lp1=1
       WAIT    tick, stop
       JMP     send
; ---- receive: DATA is already low (start bit)
rxs:   LDI     r1, 0            ; a scan code is waiting in r0: keep it
       STM     r0, [r1+0]
       LDI     r0, 1
       STM     r0, [r1+1]
       JMP     rgo
rx:    LDI     r1, 0
       STM     r1, [r1+1]
rgo:   LDI     r1, 8
       LDI     r2, 0            ; ones
rbit:  SET.T   lp1=0            ; the PC changes DATA while CLK is low
       WAIT    tick
       SET.T   lp1=1
       IN.T    lp0              ; middle of the high half
       JMP     NC, r0b
       ADDI    r2, 1
r0b:   CMPI    r1, 0
       JMP     Z, rpar          ; the 9th bit is parity, only counted
       ALU SHR r0, r0
       IN      lp0
       JMP     NC, rnx
       XORI    r0, 0x80
rnx:   JMP     r1--, rbit
rpar:  SET.T   lp1=0            ; stop bit
       WAIT    tick
       SET.T   lp1=1
       IN.T    lp0
       JMP     C, ack
       LDI     r2, 0            ; stop bit was 0: report as an error
ack:   SET     lp0=0            ; acknowledge
       SET.T   lp1=0
       WAIT    tick
       SET.T   lp1=1
       WAIT    tick, stop
       SET     lp0=1
       ANDI    r2, 1
       JMP     Z, rerr
       PUSH    r0, DATA
       JMP     rdone
rerr:  PUSH    r0, ERR
rdone: LDI     r1, 0
       LDM     r2, [r1+1]
       JMP     Z, idle
       LDM     r0, [r1+0]
       JMP     send
