; UART TX 8N1 (v2 reference program 3.1, programs-v2.asm.md). Thread 0.
; Config header: lines starting ";@" form one JSON object, read by the tests
; (verification/model2/progs.py). Strings are expressions in f (clock, Hz),
; baud, and "@label" (an address in this file). Logical pins map to physical
; pins 4t..4t+3 of the thread that runs the program unless "physical" is given.
;@ {"pins": [{"mode": "PP", "idle": 1}, {"mode": "IN", "idle": 1},
;@           {"mode": "IN", "idle": 1}, {"mode": "IN", "idle": 1}],
;@  "dout_lp": 0, "din_lp": 1, "clk_lp": 2, "msb_first": false, "clk_en": false,
;@  "tick_source": "TIMER", "per": "f / baud", "phase": 0,
;@  "events": [{"kind": 6}],
;@  "miss_policy": "TRAP", "miss_vector": "@idle"}
; Reference gives no MISS vector; "@idle" is this port's choice (see G0-5 report).

idle:  WAIT   ev0              ; timer stopped: waiting here is normal idle
       PULL   r0
frame: SET.T  tx=0             ; first timed op starts the timer: tick k = start bit
       XFER   r0, 8, out       ; ticks k+1..k+8 = data bits, LSB first
       SET.T  tx=1             ; tick k+9 = stop bit
       JMP    HE, done         ; no more data?
       PULL   r0               ; next byte, fetched during the data bits
       JMP    frame            ; next start bit on tick k+10: no gap
done:  WAIT   tick, stop       ; consume tick k+10 (end of stop bit), then stop: no MISS
       JMP    idle
