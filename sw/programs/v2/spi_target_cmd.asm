; SPI target with a command-dependent reply (PERF-13). NOT in the reference set:
; added in G0-5 because PERF-13 needs one. Mode 0. The controller sends a
; command byte = DMEM address; the target answers DMEM[cmd] in the next byte.
; No pre-queue: the reply job is posted after the command is received, so the
; SCLK half period must cover the thread's turnaround (MISS = FLAG: a late
; reply shifts, nothing is stretched).
;@ {"pins": [{"mode": "PP", "idle": 1}, {"mode": "IN", "idle": 1},
;@           {"mode": "IN", "idle": 0}, {"mode": "IN", "idle": 1}],
;@  "dout_lp": 0, "din_lp": 1, "clk_lp": 2, "msb_first": true, "clk_en": true,
;@  "cpol": 0, "cpha": 0, "tick_source": "PIN_EDGE",
;@  "events": [{"kind": 3, "pin": 3}, {"kind": 2, "pin": 3, "trap": true, "vector": "@desel"},
;@             {"kind": 0, "pin": 3}],
;@  "oe_gate_mask": 1, "oe_gate_ev": 2,
;@  "miss_policy": "FLAG"}

idle:  WAIT.Q  ev0, idle        ; wait for CS to fall
       XFER    8, in            ; command byte
       MFS     r0, RX
       LDM     r1, [r0+0]       ; reply = DMEM[cmd]
       XFER    r1, 8, out       ; must be active before the first edge of byte 2
       PUSH    r0, DATA         ; report the command
       MFS     r2, RX           ; out job's result (discard, avoids OVERRUN)
       JMP     idle
desel: JMP     idle             ; CS rise: lane cancelled, MISO off by the gate
