; JTAG target: a complete TAP (all 16 states) in software, on one thread.
; LP0 TDO (driven only in Shift-DR / Shift-IR), LP1 TDI, LP2 TCK, LP3 TMS.
; 4-bit IR: 1 = IDCODE (selected by reset), 2 = USER, anything else = BYPASS.
; USER is an 8-bit register to and from the host: Capture-DR takes the next
; host byte (0 if there is none), Update-DR pushes what the probe shifted in.
; No TRST: five TCKs with TMS = 1 reset it.
; TCK is watched as a level, so a step may be late by up to half a period.
; Data memory (written by the host before ENABLE, see jtag_target_dmem() in
; sw/tick/jtag.py): 0..31 next state for [state, TMS]; 32..35 the register being
; shifted; 36..39 IDCODE; 44/45/46 DR and 60/61/62 IR: bit mask of the TDI end,
; byte pointer, number of bytes - 1.
; Table entry = 2 * state, bit 7 = state with an action, bits 7,6 = shift state.
; Registers: r0 state, r1 bits left in this byte, r2 shift byte.
; EV0 = TCK high, EV1 = TCK low.
;@ {"pins": [{"mode": "PP", "idle": 1}, {"mode": "IN", "idle": 1},
;@           {"mode": "IN", "idle": 0}, {"mode": "IN", "idle": 1}],
;@  "dout_lp": 0, "din_lp": 1, "clk_lp": 2, "msb_first": false, "clk_en": false,
;@  "tick_source": "TIMER", "per": 16.0,
;@  "events": [{"kind": 1, "pin": 2}, {"kind": 0, "pin": 2}],
;@  "miss_policy": "FLAG"}

start: SET.E   lp0=0
       LDI     r0, 0x80         ; Test-Logic-Reset
       JMP     tlr

loop:  WAIT    ev1              ; TCK falls
       SET.E   lp0=0            ; TDO off outside the shift states
       WAIT    ev0              ; TCK rises
tms:   IN      lp3
       JMP     NC, look
       ADDI    r0, 1
look:  LDM     r0, [r0+0]       ; addresses wrap at 64, so the flag bits drop out
       CMPI    r0, 0x80
       JMP     C, loop          ; nothing to do in this state
       CMPI    r0, 0xC0
       JMP     NC, shift
       CMPI    r0, 0x86
       JMP     Z, capdr
       CMPI    r0, 0x96
       JMP     Z, capir
       CMPI    r0, 0x9E
       JMP     Z, updir
       CMPI    r0, 0x90
       JMP     Z, upddr
tlr:   LDI     r2, 1            ; reset selects IDCODE
updir: ANDI    r2, 0x0F
       LDI     r1, 0x80         ; mask and size of the selected data register
       LDI     r3, 3
       CMPI    r2, 1
       JMP     Z, wr
       LDI     r3, 0
       CMPI    r2, 2
       JMP     Z, wr
       LDI     r1, 1
wr:    LDI     r2, 0
       STM     r1, [r2+44]
       STM     r3, [r2+46]
       JMP     loop

shift: WAIT    ev1
       ALU MOV r3, r2
       ALU SHR r3, r3
       JMP     C, s1
       SET     lp0=0
       JMP     srise
s1:    SET     lp0=1
srise: WAIT    ev0
       ALU SHR r2, r2
       IN      lp1
       JMP     NC, snext
       LDM     r3, [r0+40]
       ALU XOR r2, r3
snext: JMP     r1--, tms
       LDM     r1, [r0+41]      ; byte done: store it, take the next one
       STM     r2, [r1+32]
       ADDI    r1, 1
       LDM     r3, [r0+42]
       ALU AND r1, r3
       STM     r1, [r0+41]
       LDM     r2, [r1+32]
       LDI     r1, 7
       JMP     tms

capdr: LDI     r1, 0
       STM     r1, [r1+45]
       LDM     r3, [r1+46]
       JMP     Z, cap1
       LDM     r2, [r1+36]      ; IDCODE
       LDM     r3, [r1+37]
       STM     r3, [r1+33]
       LDM     r3, [r1+38]
       STM     r3, [r1+34]
       LDM     r3, [r1+39]
       STM     r3, [r1+35]
       JMP     cap7
cap1:  LDI     r2, 0
       LDM     r3, [r1+44]
       CMPI    r3, 1
       JMP     Z, cap7          ; BYPASS
       JMP     HE, cap7
       PULL    r2
cap7:  LDI     r1, 7
       JMP     loop
capir: LDI     r2, 1            ; IEEE 1149.1: the two low bits read 01
       JMP     cap7

upddr: LDI     r1, 0
       LDM     r3, [r1+46]
       JMP     NZ, loop
       LDM     r3, [r1+44]
       CMPI    r3, 1
       JMP     Z, loop
       PUSH    r2, DATA         ; USER; the host must keep up (8 entries)
       JMP     loop
