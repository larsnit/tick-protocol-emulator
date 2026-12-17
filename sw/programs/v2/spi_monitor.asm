; SPI monitor (v2 reference 3.2), same program on both threads: T0 DIN = MOSI,
; T1 DIN = MISO (parameter data_pad). Nothing is ever driven.
; LP0 unused, LP1 = data (DIN), LP2 = SCLK, LP3 = CS, all inputs.
;@ {"defaults": {"cpol": 0, "cpha": 0},
;@  "pins": [{"mode": "IN", "idle": 1, "physical": "data_pad"},
;@           {"mode": "IN", "idle": 1, "physical": "data_pad"},
;@           {"mode": "IN", "idle": "cpol", "physical": "sclk_pad"},
;@           {"mode": "IN", "idle": 1, "physical": "cs_pad"}],
;@  "dout_lp": 0, "din_lp": 1, "clk_lp": 2, "msb_first": true, "clk_en": true,
;@  "cpol": "cpol", "cpha": "cpha",
;@  "tick_source": "PIN_EDGE",
;@  "events": [{"kind": 3, "pin": 3}, {"kind": 2, "pin": 3, "trap": true, "vector": "@end"}],
;@  "miss_policy": "FLAG"}

idle:  WAIT.Q  ev0, idle
       XFER    8, in
loop:  XFER    8, in            ; next byte queued behind the current one
       MFS     r0, RX
       PUSH    r0, DATA
       JMP     loop
end:   PUSH    r0, EOF          ; transaction over; a partial byte is dropped
       JMP     idle
