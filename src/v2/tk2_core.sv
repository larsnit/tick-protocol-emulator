// Tick v2 core: two-thread barrel, X stage (requirements 0.2.8 §4, §4a).
//
// One next-state process mirrors the ISS core (sw/tick/iss2.py, Core.compute)
// in the same order: ERR.MAP from last cycle's pin losers; the enable edge
// (CORE-12); parity; RUN; lane traps for both threads (CORE-08, the slot's X is
// squashed); the slot thread's wake check (CORE-07) and, in the same cycle,
// its instruction (CORE-04).
//
// Fetch (CORE-02, IMEM-01): the instruction word for the X of cycle c+1 is
// read synchronously at the end of cycle c from the next-state PC of the
// thread that owns slot c+1 (the other thread). `imem_rdata` is therefore the
// word at this slot thread's PC.
//
// Every input from a lane, the FIFOs or the pin unit is a register of that
// block (SYS-04). Lane requests and SIG are registered here (CON-02: a request
// issued in X in cycle n is seen by the lane in n+1). FIFO pop/push, the data
// memory store and the configuration write are strobes of the X cycle that
// the owning block applies at the clock edge, as the ISS commits them.
import tk2_pkg::*;

module tk2_core (
  input  logic                            clk,
  input  logic                            rst_n,
  input  logic                            run,
  input  logic [1:0]                      enable_w,    // host ENABLE
  input  logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t0,
  input  logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t1,
  input  logic [1:0]                      cfg_ok,      // enable_ok, CFG-06
  input  logic [1:0]                      cfg_err_set, // CFG-02: host write to an enabled block
  input  tk2_pkg::lane_out_t              lane_t0,
  input  tk2_pkg::lane_out_t              lane_t1,
  input  logic [tk2_pkg::N_LP-1:0]        map_lose_t0,
  input  logic [tk2_pkg::N_LP-1:0]        map_lose_t1,
  // FIFO status and head, registered in the FIFO block
  input  logic [1:0]                      h2t_empty,
  input  logic [1:0]                      t2h_full,
  input  logic [7:0]                      h2t_byte_t0,
  input  logic [7:0]                      h2t_byte_t1,
  input  logic [1:0]                      h2t_last,
  input  logic [1:0]                      h2t_cmd,
  // visible pin levels (pin unit synchroniser / filter registers, CON-05)
  input  logic [tk2_pkg::N_PHYS-1:0]      vis_raw,
  input  logic [tk2_pkg::N_PHYS-1:0]      vis_filt,
  // instruction memory: synchronous read
  input  logic [15:0]                     imem_rdata,
  output logic [6:0]                      imem_raddr,
  // data memory: one port (DMEM-02), combinational read, store at the edge
  output logic [5:0]                      dmem_addr,
  input  logic [7:0]                      dmem_rdata,
  output logic                            dmem_we,
  output logic [7:0]                      dmem_wdata,
  // FIFO strobes of this X (FIFO-02 exception: act at this edge)
  output logic [1:0]                      fifo_pop,
  output logic [1:0]                      fifo_push,
  output logic [1:0]                      push_tag,
  output logic [7:0]                      push_data,
  // MTS PER/PHASE/ECFG (CFG-05): applied to the thread block at this edge
  output logic                            cfg_we,
  output logic                            cfg_thread,
  output logic [3:0]                      cfg_spr,
  output logic [7:0]                      cfg_wdata,
  // registered lane interface (LANE-04)
  output logic [1:0]                      enable_r,
  output tk2_pkg::lane_req_t              req_t0,
  output tk2_pkg::lane_req_t              req_t1,
  output logic [1:0]                      sig,
  // state for the shadow comparison and formal
  output tk2_pkg::thread_st_t             st_t0,
  output tk2_pkg::thread_st_t             st_t1,
  output logic                            parity,
  output logic                            x_valid      // the slot thread executed
);

  // Opcodes (ISA §4a)
  localparam logic [3:0] OP_SET = 4'd0, OP_IN = 4'd1, OP_WAIT = 4'd2, OP_JMP = 4'd3,
                         OP_LDI = 4'd4, OP_ALU = 4'd5, OP_XFER = 4'd6, OP_PULL = 4'd7,
                         OP_PUSH = 4'd8, OP_MFS = 4'd9, OP_MTS = 4'd10, OP_LDM = 4'd11,
                         OP_ALUI = 4'd12;
  // SPRs
  localparam logic [3:0] SPR_RX = 4'd0, SPR_RXH = 4'd1, SPR_TIME_L = 4'd2,
                         SPR_TIME_H = 4'd3, SPR_EVF = 4'd4, SPR_ERR = 4'd5,
                         SPR_PER_L = 4'd6, SPR_PER_M = 4'd7, SPR_PER_H = 4'd8,
                         SPR_PHASE_L = 4'd9, SPR_PHASE_H = 4'd10, SPR_ECFG = 4'd11,
                         SPR_PC = 4'd12, SPR_ID = 4'd13, SPR_EVCLR = 4'd14,
                         SPR_SIG = 4'd15;

  thread_st_t q0, q1, n0, n1;
  logic       q_par, n_par;
  logic [1:0] q_en, n_en;
  lane_req_t  q_req0, q_req1, n_req0, n_req1;
  logic [1:0] q_sig, n_sig;

  assign st_t0    = q0;
  assign st_t1    = q1;
  assign parity   = q_par;
  assign enable_r = q_en;
  assign req_t0   = q_req0;
  assign req_t1   = q_req1;
  assign sig      = q_sig;

  // Slot-thread views (slot = parity)
  logic                            slot;
  // The slot view does not use the trap fields (traps read both lanes
  // directly, any parity) or TICK (the core never reads it).
  /* verilator lint_off UNUSEDSIGNAL */
  lane_out_t                       ln;
  /* verilator lint_on UNUSEDSIGNAL */
  logic [8*CFG_BYTES-1:0]          cfg_s;
  logic                            h_empty, t_full, h_last, h_cmd;
  logic [7:0]                      h_byte;

  always_comb begin
    slot    = q_par;
    ln      = slot ? lane_t1 : lane_t0;
    cfg_s   = slot ? cfg_t1 : cfg_t0;
    h_empty = h2t_empty[slot];
    t_full  = t2h_full[slot];
    h_last  = h2t_last[slot];
    h_cmd   = h2t_cmd[slot];
    h_byte  = slot ? h2t_byte_t1 : h2t_byte_t0;
  end

  // Instruction fields
  logic [3:0] op;
  logic [7:0] f_imm8;
  assign op      = imem_rdata[15:12];
  assign f_imm8  = imem_rdata[7:0];

  // Untimed IN: logical pin -> physical pin, raw or filtered (PIN-01/03)
  logic [1:0] in_lp;
  logic [2:0] in_phys, e_idx;
  logic [3:0] in_glitch;
  logic       in_level;
  always_comb begin
    in_lp = imem_rdata[10:9];
    case (in_lp)
      2'd0: in_phys = cfg_s[8*OFF_PINMAP_LO + 0 +: 3];
      2'd1: in_phys = cfg_s[8*OFF_PINMAP_LO + 4 +: 3];
      2'd2: in_phys = cfg_s[8*OFF_PINMAP_HI + 0 +: 3];
      default: in_phys = cfg_s[8*OFF_PINMAP_HI + 4 +: 3];
    endcase
    in_glitch = cfg_s[8*OFF_GLITCH +: 4];
    in_level = in_glitch[in_lp] ? vis_filt[in_phys] : vis_raw[in_phys];
    e_idx = {1'b0, imem_rdata[9:8] + 2'd2};  // JMP E0..E3 = cond 6..9
  end

  // Working copy of the slot thread and scratch
  thread_st_t th;
  lane_req_t  rq;
  logic       x_do, squash, stall, ill_enc;
  logic [6:0] next_pc;
  logic [7:0] a, b, r8, mval, rdv;
  logic [8:0] sum9;
  logic [6:0] err_b;  // ERR byte (ISS _err_byte); MISS/OVERRUN/ARB are lane-owned
  logic       jtake;
  logic [1:0] rdi, rsi;

  function automatic logic [7:0] cfg_read(input logic [8*CFG_BYTES-1:0] c, input logic [3:0] s);
    case (s)
      SPR_PER_L:   return c[8*OFF_PER_L +: 8];
      SPR_PER_M:   return c[8*OFF_PER_M +: 8];
      SPR_PER_H:   return {4'd0, c[8*OFF_PER_H +: 4]};
      SPR_PHASE_L: return c[8*OFF_PHASE_L +: 8];
      SPR_PHASE_H: return c[8*OFF_PHASE_H +: 8];
      // ECFG alias: [0] MSB_FIRST, [1] CLK_EN, [2] CPHA, [3] CPOL
      default:     return {4'd0, c[8*OFF_CLKCFG + 0], c[8*OFF_CLKCFG + 1],
                           c[8*OFF_ENGINE + 7], c[8*OFF_ENGINE + 6]};
    endcase
  endfunction

  function automatic thread_st_t reset_thread(input logic [7:0] tl, input logic [6:0] pc0);
    thread_st_t r;
    r = '0;
    r.pc = pc0;
    r.time_latch = tl;  // the TIME_H latch is not part of the CORE-12 reset
    return r;
  endfunction

  always_comb begin
    n0 = q0;
    n1 = q1;
    n_par = ~q_par;
    n_req0 = '0;
    n_req1 = '0;
    n_sig = 2'b00;
    x_do = 1'b0;
    squash = 1'b0;
    stall = 1'b0;
    ill_enc = 1'b0;
    rq = '0;
    th = '0;
    next_pc = '0;
    a = '0; b = '0; r8 = '0; mval = '0; rdv = '0; sum9 = '0; err_b = '0; jtake = 1'b0;
    rdi = '0; rsi = '0;
    dmem_we = 1'b0;
    dmem_wdata = '0;
    fifo_pop = 2'b00;
    fifo_push = 2'b00;
    push_tag = '0;
    push_data = '0;
    cfg_we = 1'b0;
    cfg_thread = 1'b0;
    cfg_spr = '0;
    cfg_wdata = '0;

    // ERR.MAP from the pin unit's registered losers (PIN-05)
    if (|map_lose_t0) n0.map_err = 1'b1;
    if (|map_lose_t1) n1.map_err = 1'b1;

    // CORE-12 enable edge; CFG-06 rejection
    n_en = enable_w;
    if (enable_w[0] && !q_en[0]) begin
      if (cfg_ok[0]) n0 = reset_thread(n0.time_latch, cfg_t0[8*OFF_START_PC +: 7]);
      else begin n0.cfg_err = 1'b1; n_en[0] = 1'b0; end
    end
    if (enable_w[1] && !q_en[1]) begin
      if (cfg_ok[1]) n1 = reset_thread(n1.time_latch, cfg_t1[8*OFF_START_PC +: 7]);
      else begin n1.cfg_err = 1'b1; n_en[1] = 1'b0; end
    end

    if (run) begin
      // CORE-08: traps from the registered lane request, any parity
      if (lane_t0.trap_req && q_en[0]) begin
        n0.pc = lane_t0.trap_vec;
        if (lane_t0.trap_ev) n0.evf = lane_t0.evf;
        n0.wreason = WR_NONE;
        n0.lane_in = 1'b0;
        if (!slot) squash = 1'b1;
      end
      if (lane_t1.trap_req && q_en[1]) begin
        n1.pc = lane_t1.trap_vec;
        if (lane_t1.trap_ev) n1.evf = lane_t1.evf;
        n1.wreason = WR_NONE;
        n1.lane_in = 1'b0;
        if (slot) squash = 1'b1;
      end

      if (!squash && q_en[slot]) begin
        th = slot ? n1 : n0;

        // CORE-07 wake check (visible state only, CON-07)
        case (th.wreason)
          WR_FIFO_PULL: if (!h_empty) th.wreason = WR_NONE;
          WR_FIFO_PUSH: if (!t_full) th.wreason = WR_NONE;
          WR_MFS_RX:    if (ln.result_valid) th.wreason = WR_NONE;
          WR_LANE: if (ln.wake) begin
            if (th.lane_in) begin
              th.c = ln.int_bit;
              th.z = !ln.int_bit;
            end else begin
              th.evf = ln.evf;
            end
            th.wreason = WR_NONE;
            th.lane_in = 1'b0;
          end
          default: ;
        endcase

        if (th.wreason == WR_NONE) begin
          x_do = 1'b1;
          // G2-Q1: encodings the assembler never emits run as reserved (CORE-13)
          ill_enc = (op == OP_WAIT && imem_rdata[9] &&
                     (imem_rdata[4] || imem_rdata[10]))  // WAIT.Q+TICK; TICK with rearm/idle
                 || (op == OP_XFER && (imem_rdata[5:4] == 2'd3 ||
                     (imem_rdata[5:4] != 2'd1 && imem_rdata[9])));  // out/both with n > 8
          err_b = {th.ill, th.cfg_err, th.map_err, ln.arb, ln.overrun, th.under, ln.miss};
          next_pc = th.pc + 7'd1;
          case (ill_enc ? 4'd15 : op)
            OP_SET: begin
              if (imem_rdata[11] && ln.credit == 2'd0) stall = 1'b1;  // CORE-05/06
              else begin
                rq.valid = 1'b1;
                rq.kind = RK_SET;
                rq.timed = imem_rdata[11];
                rq.oe = imem_rdata[10];
                rq.mask = {4'd0, imem_rdata[9:6]};
                rq.val = imem_rdata[5:2];
                th.pc = next_pc;
              end
            end
            OP_IN: begin
              if (imem_rdata[11]) begin
                if (ln.credit == 2'd0) stall = 1'b1;
                else begin
                  rq.valid = 1'b1;
                  rq.kind = RK_IN;
                  rq.timed = 1'b1;
                  rq.lp = imem_rdata[10:9];
                  th.pc = next_pc;
                  th.wreason = WR_LANE;
                  th.lane_in = 1'b1;
                end
              end else begin
                // untimed IN: the visible level of the mapped pin (CON-05)
                th.c = in_level;
                th.z = !in_level;
                th.pc = next_pc;
              end
            end
            OP_WAIT: begin
              if (imem_rdata[4]) begin
                // WAIT.Q (Q-12): TICK in the mask is rejected by the assembler
                // (ISA-03); the core ignores that bit.
                if (ln.credit == 2'd0) stall = 1'b1;
                else begin
                  rq.valid = 1'b1;
                  rq.kind = RK_WAITQ;
                  rq.timed = 1'b1;
                  rq.wait_mask = {1'b0, imem_rdata[8:5]};
                  rq.wait_tc = imem_rdata[11:10];
                  th.pc = next_pc;
                end
              end else begin
                if (imem_rdata[9] && ln.credit == 2'd0) stall = 1'b1;
                else begin
                  rq.valid = 1'b1;
                  rq.kind = RK_WAIT;
                  rq.timed = imem_rdata[9];
                  rq.wait_mask = imem_rdata[9:5];
                  rq.wait_tc = imem_rdata[11:10];
                  th.pc = next_pc;
                  th.wreason = WR_LANE;
                  th.lane_in = 1'b0;
                end
              end
            end
            OP_JMP: begin
              case (imem_rdata[11:8])
                4'd0:  jtake = 1'b1;
                4'd1:  jtake = th.z;
                4'd2:  jtake = !th.z;
                4'd3:  jtake = th.c;
                4'd4:  jtake = !th.c;
                4'd5: begin  // R1DEC
                  jtake = th.regs[1] != 8'd0;
                  th.regs[1] = th.regs[1] - 8'd1;
                  th.z = th.regs[1] == 8'd0;
                end
                4'd6, 4'd7, 4'd8, 4'd9: jtake = th.evf[e_idx];  // E0..E3
                4'd10: jtake = th.evf[4];
                4'd11: jtake = th.last;
                4'd12: jtake = th.cmd;
                4'd13: jtake = h_empty;
                4'd14: jtake = err_b != 7'd0;
                default: jtake = ln.arb;  // ARB
              endcase
              th.pc = jtake ? imem_rdata[7:1] : next_pc;
            end
            OP_LDI: begin
              rdi = imem_rdata[11:10];
              th.regs[rdi] = f_imm8;
              th.z = f_imm8 == 8'd0;
              th.pc = next_pc;
            end
            OP_ALU: begin
              rdi = imem_rdata[8:7];
              rsi = imem_rdata[6:5];
              a = th.regs[rdi];
              b = th.regs[rsi];
              case (imem_rdata[11:9])
                3'd0: begin r8 = b; sum9 = '0; end                         // MOV
                3'd1: begin sum9 = {1'b0, a} + {1'b0, b}; r8 = sum9[7:0]; end  // ADD
                3'd2: begin sum9 = {1'b0, a} - {1'b0, b}; r8 = sum9[7:0]; end  // SUB (borrow)
                3'd3: begin r8 = a & b; sum9 = '0; end
                3'd4: begin r8 = a | b; sum9 = '0; end
                3'd5: begin r8 = a ^ b; sum9 = '0; end
                3'd6: begin sum9 = {1'b0, a} - {1'b0, b}; r8 = sum9[7:0]; end  // CMP
                default: begin r8 = {1'b0, a[7:1]}; sum9 = {a[0], 8'd0}; end  // SHR
              endcase
              th.z = r8 == 8'd0;
              th.c = sum9[8];
              if (imem_rdata[11:9] != 3'd6) th.regs[rdi] = r8;
              th.pc = next_pc;
            end
            OP_ALUI: begin
              rdi = imem_rdata[9:8];
              a = th.regs[rdi];
              case (imem_rdata[11:10])
                2'd0: begin sum9 = {1'b0, a} + {1'b0, f_imm8}; r8 = sum9[7:0]; end  // ADDI
                2'd1: begin r8 = a & f_imm8; sum9 = '0; end                         // ANDI
                2'd2: begin r8 = a ^ f_imm8; sum9 = '0; end                         // XORI
                default: begin sum9 = {1'b0, a} - {1'b0, f_imm8}; r8 = sum9[7:0]; end  // CMPI
              endcase
              th.z = r8 == 8'd0;
              th.c = sum9[8];
              if (imem_rdata[11:10] != 2'd3) th.regs[rdi] = r8;
              th.pc = next_pc;
            end
            OP_XFER: begin
              if (ln.credit == 2'd0) stall = 1'b1;
              else begin
                rsi = imem_rdata[11:10];
                rq.valid = 1'b1;
                rq.kind = RK_XFER;
                rq.timed = 1'b1;
                rq.mode = imem_rdata[5:4];
                rq.n = {1'b0, imem_rdata[9:6]} + 5'd1;
                rq.data = (imem_rdata[5:4] != 2'd1) ? th.regs[rsi] : 8'd0;
                th.pc = next_pc;
              end
            end
            OP_PULL: begin
              rdi = imem_rdata[11:10];
              if (h_empty) begin
                if (imem_rdata[9]) begin  // PULL.NB: default byte, sticky UNDER
                  th.under = 1'b1;
                  th.regs[rdi] = cfg_s[8*OFF_DEFAULT +: 8];
                  th.z = cfg_s[8*OFF_DEFAULT +: 8] == 8'd0;
                  th.pc = next_pc;
                end else begin
                  th.wreason = WR_FIFO_PULL;
                end
              end else begin
                th.regs[rdi] = h_byte;
                th.last = h_last;
                th.cmd = h_cmd;
                th.z = h_byte == 8'd0;
                fifo_pop[slot] = 1'b1;
                th.pc = next_pc;
              end
            end
            OP_PUSH: begin
              if (t_full) th.wreason = WR_FIFO_PUSH;
              else begin
                fifo_push[slot] = 1'b1;
                push_tag = imem_rdata[9:8];
                push_data = th.regs[imem_rdata[11:10]];
                th.pc = next_pc;
              end
            end
            OP_MFS: begin
              rdi = imem_rdata[11:10];
              rdv = 8'd0;
              case (imem_rdata[9:6])
                SPR_RX: begin
                  if (!ln.result_valid) th.wreason = WR_MFS_RX;
                  else begin
                    rdv = ln.result[7:0];
                    th.c = ln.result[8];
                    rq.valid = 1'b1;
                    rq.kind = RK_RX_TAKE;
                  end
                end
                SPR_RXH:    rdv = ln.result[15:8];
                SPR_TIME_L: begin
                  rdv = ln.time_v[7:0];
                  th.time_latch = ln.time_v[15:8];  // TMR-08
                end
                SPR_TIME_H: rdv = th.time_latch;
                SPR_EVF:    rdv = {3'd0, th.evf};
                SPR_ERR:    rdv = {1'b0, err_b};
                SPR_PC:     rdv = {1'b0, th.pc};
                SPR_ID:     rdv = ID_V2;
                SPR_EVCLR:  rdv = {4'd0, ln.ev_pending};
                SPR_SIG:    rdv = 8'd0;
                default:    rdv = cfg_read(cfg_s, imem_rdata[9:6]);
              endcase
              if (th.wreason == WR_NONE) begin
                th.regs[rdi] = rdv;
                th.z = rdv == 8'd0;
                th.pc = next_pc;
              end
            end
            OP_MTS: begin
              mval = th.regs[imem_rdata[11:10]];
              th.pc = next_pc;
              case (imem_rdata[9:6])
                SPR_PC: th.pc = mval[6:0];
                SPR_SIG: n_sig[~slot] = 1'b1;  // ISA-01
                SPR_ERR: begin
                  // W1C: core-owned bits here; MISS/OVERRUN/ARB in the lane
                  if (mval[1]) th.under = 1'b0;
                  if (mval[4]) th.map_err = 1'b0;
                  if (mval[5]) th.cfg_err = 1'b0;
                  if (mval[6]) th.ill = 1'b0;
                  rq.valid = 1'b1;
                  rq.kind = RK_ERR_CLR;
                  rq.mask = mval;
                end
                SPR_PER_L, SPR_PER_M, SPR_PER_H, SPR_PHASE_L, SPR_PHASE_H, SPR_ECFG: begin
                  cfg_we = 1'b1;
                  cfg_thread = slot;
                  cfg_spr = imem_rdata[9:6];
                  cfg_wdata = mval;
                end
                SPR_EVCLR: begin
                  rq.valid = 1'b1;
                  rq.kind = RK_EVCLR;
                  rq.mask = mval;
                end
                default: ;  // read-only SPRs
              endcase
            end
            OP_LDM: begin
              if (imem_rdata[11]) begin
                dmem_we = 1'b1;
                dmem_wdata = th.regs[imem_rdata[10:9]];
              end else begin
                th.regs[imem_rdata[10:9]] = dmem_rdata;
                th.z = dmem_rdata == 8'd0;
              end
              th.pc = next_pc;
            end
            default: begin  // reserved: NOP + sticky ERR.ILL (CORE-13)
              th.ill = 1'b1;
              th.pc = next_pc;
            end
          endcase
        end

        // A stall leaves the thread as the wake check left it (CORE-06)
        if (stall) rq = '0;
        if (slot) begin n1 = th; n_req1 = rq; end
        else       begin n0 = th; n_req0 = rq; end
      end
    end

    // CFG-02 sticky ERR.CFG from the configuration block: applied last, as
    // the ISS commits host operations after the core.
    if (cfg_err_set[0]) n0.cfg_err = 1'b1;
    if (cfg_err_set[1]) n1.cfg_err = 1'b1;
  end

  assign x_valid = x_do;

  // DMEM address (DMEM-01: mod DMEM_BYTES). Registers are unchanged by the
  // trap and wake steps, so the committed registers of the slot thread give
  // the same address as the X-stage copy, without a loop through the read.
  logic [3:0][7:0] qs_regs;
  assign qs_regs = q_par ? q1.regs : q0.regs;
  assign dmem_addr = qs_regs[imem_rdata[8:7]][5:0] + imem_rdata[6:1];
  // Fetch address for slot c+1, owned by the other thread, whose PC changes
  // only by an enable edge (CORE-12) or a trap (CORE-08) while it is not the
  // slot thread. On an enable edge the address is START_PC whether or not
  // CFG-06 accepts the enable: a rejected enable leaves the thread disabled,
  // so the word is never executed. This keeps the configuration check
  // (cfg_ok) off the IMEM read path (PERF-01, gate 4); the formal property
  // CORE-02 checks the address for every enabled thread.
  logic [6:0] fpc0, fpc1;
  assign fpc0 = (enable_w[0] && !q_en[0]) ? cfg_t0[8*OFF_START_PC +: 7]
              : (run && lane_t0.trap_req && q_en[0]) ? lane_t0.trap_vec : q0.pc;
  assign fpc1 = (enable_w[1] && !q_en[1]) ? cfg_t1[8*OFF_START_PC +: 7]
              : (run && lane_t1.trap_req && q_en[1]) ? lane_t1.trap_vec : q1.pc;
  assign imem_raddr = q_par ? fpc0 : fpc1;  // the other thread owns slot c+1

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      q0 <= '0;
      q1 <= '0;
      q_par <= 1'b0;
      q_en <= 2'b00;
      q_req0 <= '0;
      q_req1 <= '0;
      q_sig <= 2'b00;
    end else begin
      q0 <= n0;
      q1 <= n1;
      q_par <= n_par;
      q_en <= n_en;
      q_req0 <= n_req0;
      q_req1 <= n_req1;
      q_sig <= n_sig;
    end
  end

endmodule
