; SPI target with static replies prepared one byte ahead (v2 reference 3.2).
; LP0 MISO (OE gated by EV2 = CS low), LP1 MOSI, LP2 SCLK, LP3 CS.
;@ {"defaults": {"cpol": 0, "cpha": 0},
;@  "pins": [{"mode": "PP", "idle": 1}, {"mode": "IN", "idle": 1},
;@           {"mode": "IN", "idle": "cpol"}, {"mode": "IN", "idle": 1}],
;@  "dout_lp": 0, "din_lp": 1, "clk_lp": 2, "msb_first": true, "clk_en": true,
;@  "cpol": "cpol", "cpha": "cpha",
;@  "tick_source": "PIN_EDGE",
;@  "events": [{"kind": 3, "pin": 3}, {"kind": 2, "pin": 3, "trap": true, "vector": "@desel"},
;@             {"kind": 0, "pin": 3}],
;@  "oe_gate_mask": 1, "oe_gate_ev": 2,
;@  "miss_policy": "DEFAULT", "default_byte": 255}

idle:  WAIT.Q  ev0, idle        ; park the lane: SCLK edges for other targets are ignored
       PULL.NB r0               ; first reply (DEFAULT + UNDER if the host has none)
       XFER    r0, 8, both      ; queued behind the wait: bit 7 driven the cycle CS falls is seen
loop:  PULL.NB r0               ; reply n+1
       XFER    r0, 8, both      ; queued: no gap at the byte boundary
       MFS     r1, RX           ; byte n from the controller
       PUSH    r1, DATA
       JMP     loop
desel: PUSH    r1, EOF          ; CS-rise trap: lane already cancelled, MISO off by the gate
       JMP     idle
