; I2C monitor (v2 reference 3.3). Ticks = SCL rising edges (engine clock
; off), DIN = SDA, nothing driven. EV0 = START trap -> st, EV1 = STOP trap -> sp.
;@ {"defaults": {"sda_pad": 0, "scl_pad": 1},
;@  "pins": [{"mode": "IN", "idle": 1, "glitch_filter": true, "physical": "sda_pad"},
;@           {"mode": "IN", "idle": 1, "glitch_filter": true, "physical": "scl_pad"},
;@           {"mode": "IN", "idle": 1, "physical": "sda_pad"},
;@           {"mode": "IN", "idle": 1, "physical": "sda_pad"}],
;@  "dout_lp": 2, "din_lp": 0, "clk_lp": 1, "msb_first": true, "clk_en": false,
;@  "tick_source": "PIN_EDGE", "tick_on_rise": true, "tick_pin": 1,
;@  "events": [{"kind": 4, "pin": 0, "qual_pin": 1, "trap": true, "vector": "@st"},
;@             {"kind": 5, "pin": 0, "qual_pin": 1, "trap": true, "vector": "@sp"}],
;@  "miss_policy": "FLAG"}

; Ticks = SCL rising edges only (engine clock off), DIN = SDA, nothing driven.
; EV0 = START trap → st, EV1 = STOP trap → sp. One host word per byte.
idle:  WAIT    0, idle
st:    LDI     r0, 0x01
       PUSH    r0, EVT          ; START (or repeated START)
byte:  XFER    8, in
       XFER    1, in            ; the ACK bit, as a separate result
       MFS     r0, RX
       MFS     r1, RX           ; Z = ACK
       JMP     NZ, nak
       PUSH    r0, DATA         ; acknowledged byte
       JMP     byte
nak:   PUSH    r0, EOF          ; byte that was NACKed
       JMP     byte
sp:    LDI     r0, 0x02
       PUSH    r0, EVT          ; STOP
       WAIT    0, idle
