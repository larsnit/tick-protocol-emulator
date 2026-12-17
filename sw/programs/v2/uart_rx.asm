; UART RX 8N1 with the queued event-wait (v2 reference program 3.1, revised in
; G0-5 after finding R1, Lars 17 Dec 2026). Thread 1. The whole frame is one
; queued 10-bit job and the next frame is armed and queued before the thread
; handles this one, so the thread has a full frame time instead of ~PER/2
; (the IN.T version missed tick 0 with senders 2-3 % fast below PER 18).
;@ {"pins": [{"mode": "IN", "idle": 1, "glitch_filter": true}, {"mode": "IN", "idle": 1},
;@           {"mode": "IN", "idle": 1}, {"mode": "IN", "idle": 1}],
;@  "dout_lp": 1, "din_lp": 0, "clk_lp": 2, "msb_first": false, "clk_en": false,
;@  "tick_source": "TIMER", "per": "f / baud", "phase": "round(f / baud / 2)",
;@  "events": [{"kind": 3, "pin": 0}],
;@  "miss_policy": "FLAG"}

arm:    WAIT.Q ev0, rearm
        XFER   10, in          ; frame n: start + 8 data + stop (tick 0 = mid start bit)
next:   WAIT.Q ev0, rearm      ; arm frame n+1 behind it
        XFER   10, in          ; and queue its bits (stalls on credit if 2 ahead)
        MFS    r0, RX          ; sleeps until frame n is in; r0 = start, d0..d6
        MFS    r1, RXH         ; r1 bit0 = d7, bit1 = stop
        ALU    SHR r0, r0      ; C := start bit
        JMP    C, next         ; start read 1: glitch, not a frame
        ALU    SHR r1, r1      ; C := d7, r1 bit0 := stop
        JMP    NC, d7lo
        XORI   r0, 0x80
d7lo:   ANDI   r1, 1           ; Z := (stop == 0)
        JMP    Z, ferr
        PUSH   r0, DATA
        JMP    next
ferr:   PUSH   r0, ERR
        JMP    next
