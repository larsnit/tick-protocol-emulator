; I2C target: register-map device at 0x50 served from DMEM (v2 reference 3.3).
; Port note (finding I1): the reference sets DOUT = DIN = LP0, which ENG-09
; rejects with the engine clock on; DIN is LP2, an input on the SDA pad.
; Port fix (finding I2): each ACK job's 1-bit result is read and discarded;
; the reference left them in RX, so MFS RX returned the ACK instead of data.
;@ {"defaults": {"sda_pad": 0, "scl_pad": 1},
;@  "pins": [{"mode": "OD", "idle": 1, "glitch_filter": true, "physical": "sda_pad"},
;@           {"mode": "OD", "idle": 1, "glitch_filter": true, "physical": "scl_pad"},
;@           {"mode": "IN", "idle": 1, "glitch_filter": true, "physical": "sda_pad"},
;@           {"mode": "IN", "idle": 1, "physical": "sda_pad"}],
;@  "dout_lp": 0, "din_lp": 2, "clk_lp": 1, "msb_first": true, "clk_en": true,
;@  "cpol": 1, "cpha": 1, "drv_dly": 15, "tick_source": "PIN_EDGE",
;@  "events": [{"kind": 4, "pin": 0, "qual_pin": 1, "trap": true, "vector": "@addr"},
;@             {"kind": 5, "pin": 0, "qual_pin": 1, "trap": true, "vector": "@idle"}],
;@  "miss_policy": "STRETCH"}

; I2C target, 24C00-style: write = pointer then data; read = data from pointer on
idle:  WAIT    0, idle           ; empty mask: sleep until a trap; timer stopped (no MISS)
addr:  XFER    8, in            ; START trap lands here; this post marks the lane running
       MFS     r0, RX           ; address byte
       ALU     MOV r2, r0
       ANDI    r2, 0xFE
       CMPI    r2, 0xA0         ; 0x50 << 1
       JMP     NZ, ignore
       LDI     r1, 0x00
       XFER    r1, 1, out       ; ACK; if late, the lane stretches SCL at the 9th fall
       MFS     r2, RX           ; I2: the ACK job's result (discard, keeps RX in step)
       ANDI    r0, 0x01         ; R/W
       JMP     NZ, read
       XFER    8, in            ; write: first byte = register pointer
       XFER    r1, 1, out       ; ACK queued right behind it
       MFS     r3, RX
       MFS     r2, RX           ; I2: ACK result (discard)
wloop: XFER    8, in            ; data byte (or a STOP / START trap ends it)
       XFER    r1, 1, out
       MFS     r0, RX
       MFS     r2, RX           ; I2: ACK result (discard)
       STM     r0, [r3+0]
       ADDI    r3, 1
       JMP     wloop
read:  LDM     r0, [r3+0]
       ADDI    r3, 1
       XFER    r0, 8, out       ; open-drain: 1 bits release SDA
       XFER    1, in            ; the controller's ACK/NACK (SDA released, P5)
       MFS     r2, RX           ; result of the out job, discarded (avoids OVERRUN)
       MFS     r2, RX           ; ACK bit: Z = 1 means ACK
       JMP     NZ, ignore       ; NACK: stop driving, wait for STOP / START
       JMP     read             ; ACK: next byte (not pre-queued: see I10)
ignore: WAIT   0, idle           ; release, stop the timer, sleep until a trap
