// Formal properties of the core (gate 2): CON-01, CON-08, CORE-02/03/05/06/
// 07/08/10/11/12 and DMEM-01/04, plus the core side of the core-lane contract
// (VER-02): lane_assume instantiated with AS_ASSERT = 1 on each request port,
// the same rules the lane proof of gate 1 assumed.
//
// The core runs with the real data memory (tk2_dmem). Everything else is free:
// the instruction word (any 16-bit value in every cycle, so every opcode and
// every reserved or illegal encoding is covered), the lane outputs, FIFO
// status, configuration bytes, enables, RUN. Lane outputs are only bounded
// to what a lane can produce (credit 0..3).
import tk2_pkg::*;

module tk2_core_ftop (
  input logic                            clk,
  input logic                            rst_n,
  input logic                            run,
  input logic [1:0]                      enable_w,
  input logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t0,
  input logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t1,
  input logic [1:0]                      cfg_ok,
  input logic [1:0]                      cfg_err_set,
  input tk2_pkg::lane_out_t              lane_t0,
  input tk2_pkg::lane_out_t              lane_t1,
  input logic [tk2_pkg::N_LP-1:0]        map_lose_t0,
  input logic [tk2_pkg::N_LP-1:0]        map_lose_t1,
  input logic [1:0]                      h2t_empty,
  input logic [1:0]                      t2h_full,
  input logic [7:0]                      h2t_byte_t0,
  input logic [7:0]                      h2t_byte_t1,
  input logic [1:0]                      h2t_last,
  input logic [1:0]                      h2t_cmd,
  input logic [tk2_pkg::N_PHYS-1:0]      vis_raw,
  input logic [tk2_pkg::N_PHYS-1:0]      vis_filt,
  input logic [15:0]                     imem_rdata,
  input logic [5:0]                      f_addr      // symbolic DMEM address (CORE-10)
);
  logic [6:0]  imem_raddr;
  logic [5:0]  dmem_addr;
  logic [7:0]  dmem_rdata, dmem_wdata, push_data, cfg_wdata;
  logic        dmem_we, cfg_we, cfg_thread, parity, x_valid;
  logic [1:0]  fifo_pop, fifo_push, push_tag, enable_r, sig;
  logic [3:0]  cfg_spr;
  lane_req_t   req_t0, req_t1;
  thread_st_t  st_t0, st_t1;

  tk2_core dut (
    .clk, .rst_n, .run, .enable_w, .cfg_t0, .cfg_t1, .cfg_ok, .cfg_err_set, .lane_t0, .lane_t1,
    .map_lose_t0, .map_lose_t1, .h2t_empty, .t2h_full, .h2t_byte_t0, .h2t_byte_t1,
    .h2t_last, .h2t_cmd, .vis_raw, .vis_filt, .imem_rdata, .imem_raddr, .dmem_addr,
    .dmem_rdata, .dmem_we, .dmem_wdata, .fifo_pop, .fifo_push, .push_tag, .push_data,
    .cfg_we, .cfg_thread, .cfg_spr, .cfg_wdata, .enable_r, .req_t0, .req_t1, .sig,
    .st_t0, .st_t1, .parity, .x_valid
  );

  tk2_dmem u_dmem (
    .clk, .core_addr(dmem_addr), .core_we(dmem_we), .core_wdata(dmem_wdata),
    .host_sel(1'b0), .host_addr(6'd0), .host_we(1'b0), .host_wdata(8'd0), .rdata(dmem_rdata)
  );

  // ---- environment ---------------------------------------------------------
  logic past_ok = 1'b0;
  always_ff @(posedge clk) past_ok <= 1'b1;
  always_comb assume (rst_n == past_ok);   // one reset, in the first cycle

  logic [5:0] f_addr_p;
  always_ff @(posedge clk) f_addr_p <= f_addr;
  always_ff @(posedge clk) if (past_ok) assume (f_addr == f_addr_p);

  // A lane's credit is 3 minus its occupancy (Q-06), never more.
  // (2-bit field: every value 0..3 is possible.)

  // ---- core-lane contract (VER-02): the gate-1 assumptions, now asserted --
  lane_assume #(.AS_ASSERT(1'b1)) u_ag0 (
    .clk, .rst_n, .req(req_t0), .enable_r(enable_r[0]), .credit(lane_t0.credit),
    .wake(lane_t0.wake), .trap_req(lane_t0.trap_req));
  lane_assume #(.AS_ASSERT(1'b1)) u_ag1 (
    .clk, .rst_n, .req(req_t1), .enable_r(enable_r[1]), .credit(lane_t1.credit),
    .wake(lane_t1.wake), .trap_req(lane_t1.trap_req));

  // ---- helpers ---------------------------------------------------------------
  logic       s;               // slot thread
  thread_st_t qs, qo;          // slot / other thread, committed
  lane_out_t  ls;
  logic [3:0] op;
  logic       trap0, trap1, trap_s, trap_o, edge_s, edge_o;
  assign s      = parity;
  assign qs     = s ? st_t1 : st_t0;
  assign qo     = s ? st_t0 : st_t1;
  assign ls     = s ? lane_t1 : lane_t0;
  assign op     = imem_rdata[15:12];
  assign trap0  = run && lane_t0.trap_req && enable_r[0];
  assign trap1  = run && lane_t1.trap_req && enable_r[1];
  assign trap_s = s ? trap1 : trap0;
  assign trap_o = s ? trap0 : trap1;
  assign edge_s = enable_w[s] && !enable_r[s];
  assign edge_o = enable_w[!s] && !enable_r[!s];

  // A lane op that needs a free entry (CORE-05): SET.T, IN.T, WAIT.Q, tick-WAIT, XFER.
  logic timed_op;
  assign timed_op = (op == 4'd0 && imem_rdata[11]) || (op == 4'd1 && imem_rdata[11]) ||
                    (op == 4'd2 && (imem_rdata[4] || imem_rdata[9])) || op == 4'd6;

  // Previous-cycle copies
  logic       p_ok, p_x, p_s, p_stall, p_trap_s, p_trap0, p_trap1, p_run;
  logic       p_iso0, p_iso1, p_pull_block, p_push_block, p_edge0, p_edge1;
  logic       pp_edge0, pp_edge1;
  logic       p_wake_wait0, p_wake_wait1;
  logic [6:0] p_pc_s, p_vec0, p_vec1, p_start0, p_start1, p_raddr;
  thread_st_t p_st0, p_st1;
  logic       p_load, p_bypass;
  logic [1:0] p_ld_reg;
  logic       known;
  logic [7:0] f_val, p_f_val;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      p_ok <= 1'b0; p_x <= 1'b0; p_s <= 1'b0; p_stall <= 1'b0; p_trap_s <= 1'b0;
      p_trap0 <= 1'b0; p_trap1 <= 1'b0; p_run <= 1'b0; p_iso0 <= 1'b0; p_iso1 <= 1'b0;
      p_pull_block <= 1'b0; p_push_block <= 1'b0; p_edge0 <= 1'b0; p_edge1 <= 1'b0;
      pp_edge0 <= 1'b0; pp_edge1 <= 1'b0; p_wake_wait0 <= 1'b0; p_wake_wait1 <= 1'b0;
      p_pc_s <= '0; p_vec0 <= '0; p_vec1 <= '0; p_start0 <= '0; p_start1 <= '0;
      p_raddr <= '0; p_st0 <= '0; p_st1 <= '0; p_load <= 1'b0; p_bypass <= 1'b0;
      p_ld_reg <= '0; known <= 1'b0; f_val <= '0; p_f_val <= '0;
    end else begin
      p_ok <= 1'b1;
      p_x <= x_valid;
      p_s <= s;
      p_run <= run;
      p_stall <= x_valid && timed_op && ls.credit == 2'd0 && !dut.ill_enc;
      p_trap_s <= trap_s;
      p_trap0 <= trap0;
      p_trap1 <= trap1;
      p_vec0 <= lane_t0.trap_vec;
      p_vec1 <= lane_t1.trap_vec;
      // CORE-03: the non-slot thread with no trap and no enable edge
      p_iso0 <= s == 1'b1 && !trap0 && !(enable_w[0] && !enable_r[0]);
      p_iso1 <= s == 1'b0 && !trap1 && !(enable_w[1] && !enable_r[1]);
      p_pull_block <= x_valid && op == 4'd7 && h2t_empty[s] && !imem_rdata[9];
      p_push_block <= x_valid && op == 4'd8 && t2h_full[s];
      p_edge0 <= enable_w[0] && !enable_r[0] && cfg_ok[0];
      p_edge1 <= enable_w[1] && !enable_r[1] && cfg_ok[1];
      pp_edge0 <= p_edge0;
      pp_edge1 <= p_edge1;
      p_start0 <= cfg_t0[8*OFF_START_PC +: 7];
      p_start1 <= cfg_t1[8*OFF_START_PC +: 7];
      p_pc_s <= qs.pc;
      p_raddr <= imem_raddr;
      p_st0 <= st_t0;
      p_st1 <= st_t1;
      // CON-08: waiting on the lane, the wake level is visible
      p_wake_wait0 <= enable_r[0] && run && st_t0.wreason == WR_LANE && lane_t0.wake && !trap0;
      p_wake_wait1 <= enable_r[1] && run && st_t1.wreason == WR_LANE && lane_t1.wake && !trap1;
      // CORE-10 / DMEM-04: the last store to f_addr, and a load from it
      if (dmem_we && dmem_addr == f_addr) begin known <= 1'b1; f_val <= dmem_wdata; end
      p_load <= x_valid && op == 4'd11 && !imem_rdata[11] && dmem_addr == f_addr && known;
      p_ld_reg <= imem_rdata[10:9];
      p_f_val <= f_val;
    end
  end

  // Sticky error bits set from outside the thread (ERR.MAP by the pin unit,
  // ERR.CFG by a host write to an enabled block, CFG-02) are not part of the
  // isolation claim.
  function automatic thread_st_t no_map(input thread_st_t t);
    thread_st_t r;
    r = t;
    r.map_err = 1'b0;
    r.cfg_err = 1'b0;
    return r;
  endfunction

  thread_st_t p_sts;
  assign p_sts = p_s ? p_st1 : p_st0;
  thread_st_t sts_now;
  assign sts_now = p_s ? st_t1 : st_t0;

  // ---- CON-01: slots ---------------------------------------------------------
  always_ff @(posedge clk) if (rst_n && p_ok) assert (parity == !p_s);
  always_comb if (rst_n) begin
    if (x_valid) assert (run && enable_r[s] && !trap_s);  // executes only when enabled, running
    // A request appears only on the thread that executed in the previous cycle.
    if (req_t0.valid) assert (p_x && !p_s);
    if (req_t1.valid) assert (p_x && p_s);
  end

  // ---- CORE-02: fetch address ------------------------------------------------
  // The word read at the end of cycle c-1 is the word at this slot's PC,
  // whenever the slot thread is enabled (the only case where it is used; a
  // rejected enable fetches START_PC for nothing, gate 4).
  always_comb if (rst_n && p_ok && enable_r[s]) assert (p_raddr == qs.pc);

  // ---- CORE-03: thread isolation ----------------------------------------------
  always_comb if (rst_n && p_ok) begin
    if (p_iso0) assert (no_map(st_t0) == no_map(p_st0));
    if (p_iso1) assert (no_map(st_t1) == no_map(p_st1));
  end

  // ---- CORE-06: a stalled instruction has no side effects ---------------------
  always_comb if (rst_n) begin
    if (x_valid && timed_op && ls.credit == 2'd0 && !dut.ill_enc) begin
      assert (!dmem_we && fifo_pop == 2'b00 && fifo_push == 2'b00 && !cfg_we);
    end
  end
  always_comb if (rst_n && p_ok && p_stall) begin
    assert (!(p_s ? req_t1.valid : req_t0.valid));
    assert (sig == 2'b00);
    assert (sts_now.pc == p_sts.pc && sts_now.regs == p_sts.regs);
  end

  // ---- CORE-07: blocking FIFO instructions ------------------------------------
  always_comb if (rst_n) begin
    if (x_valid && op == 4'd7 && h2t_empty[s]) assert (fifo_pop == 2'b00);
    if (x_valid && op == 4'd8 && t2h_full[s]) assert (fifo_push == 2'b00);
  end
  always_comb if (rst_n && p_ok) begin
    if (p_pull_block) assert (sts_now.wreason == WR_FIFO_PULL && sts_now.pc == p_sts.pc);
    if (p_push_block) assert (sts_now.wreason == WR_FIFO_PUSH && sts_now.pc == p_sts.pc);
  end

  // ---- CORE-08: traps ------------------------------------------------------------
  always_comb if (rst_n) begin
    if (trap_s) assert (!x_valid && !dmem_we && fifo_pop == 2'b00 && fifo_push == 2'b00 &&
                        !cfg_we);
  end
  always_comb if (rst_n && p_ok) begin
    if (p_trap0) assert (st_t0.pc == p_vec0 && st_t0.wreason == WR_NONE);
    if (p_trap1) assert (st_t1.pc == p_vec1 && st_t1.wreason == WR_NONE);
    if (p_trap_s) assert (!req_t0.valid && !req_t1.valid && sig == 2'b00);
  end

  // ---- CON-09 (core part): handler start bound -----------------------------------
  // A trap visible in cycle v (trap_req with RUN and the thread enabled) moves
  // the thread to the vector at once (CORE-08), so its first X after v is the
  // handler's first instruction, in cycle v+1 or v+2 by the slot order: within
  // the v+4 of CON-09, the rest of the bound is the lane's (cancel, idle at
  // v+1: gate 1, PIN-07). Disarmed if RUN drops or the thread is disabled.
  logic [1:0] c9_arm, c9_late;
  logic [6:0] c9_vec [2];
  for (genvar t = 0; t < 2; t++) begin : g_con09
    logic trap_t, x_t;
    assign trap_t = t ? trap1 : trap0;
    assign x_t    = x_valid && s == t[0];
    always_ff @(posedge clk or negedge rst_n) begin
      if (!rst_n) begin
        c9_arm[t] <= 1'b0; c9_late[t] <= 1'b0; c9_vec[t] <= '0;
      end else if (trap_t) begin
        c9_arm[t] <= 1'b1; c9_late[t] <= 1'b0;
        c9_vec[t] <= t ? lane_t1.trap_vec : lane_t0.trap_vec;
      end else if (c9_arm[t]) begin
        if (!run || !enable_r[t] || x_t) c9_arm[t] <= 1'b0;
        else c9_late[t] <= 1'b1;
      end
    end
    always_comb if (rst_n && c9_arm[t] && !trap_t && run && enable_r[t]) begin
      if (x_t) assert ((t ? st_t1.pc : st_t0.pc) == c9_vec[t]);
      if (c9_late[t]) assert (x_t);       // second cycle after v at the latest
    end
  end

  // ---- CORE-11: a disabled thread acts on nothing ------------------------------
  always_comb if (rst_n) begin
    for (int t = 0; t < 2; t++) begin
      if (!enable_r[t]) begin
        assert (!fifo_pop[t] && !fifo_push[t]);
        if (s == t[0]) assert (!dmem_we && !cfg_we && !x_valid);
      end
    end
    if (cfg_we) assert (cfg_thread == s && enable_r[s]);
  end
  always_comb if (rst_n && p_ok) begin
    // SIG goes from the executing thread to the other one
    if (sig[0]) assert (p_x && p_s);
    if (sig[1]) assert (p_x && !p_s);
  end

  // ---- CORE-12: enable edge -------------------------------------------------------
  always_comb if (rst_n) begin
    if (edge_s) assert (!x_valid);   // the edge cycle never executes for t
  end
  always_comb if (rst_n && p_ok) begin
    if (p_edge0) assert (st_t0.pc == p_start0 && st_t0.regs == '0 && !st_t0.z && !st_t0.c &&
                         !st_t0.last && !st_t0.cmd && st_t0.evf == '0 &&
                         st_t0.wreason == WR_NONE && enable_r[0]);
    if (p_edge1) assert (st_t1.pc == p_start1 && st_t1.regs == '0 && !st_t1.z && !st_t1.c &&
                         !st_t1.last && !st_t1.cmd && st_t1.evf == '0 &&
                         st_t1.wreason == WR_NONE && enable_r[1]);
    // First X at e+1 if that is t's slot, else e+2 (when running, no trap).
    if (s == 1'b0 && run && !trap0 && enable_r[0] && (p_edge0 || pp_edge0))
      assert (x_valid);
    if (s == 1'b1 && run && !trap1 && enable_r[1] && (p_edge1 || pp_edge1))
      assert (x_valid);
  end

  // ---- CON-08: wake bound -----------------------------------------------------------
  // The core's part: a thread waiting on a condition that is visible in its
  // slot executes in that slot. The lane holds WAKE as a level until the next
  // wait is accepted (lane2 LaneState.wake), and a thread's slot comes every
  // other cycle, so a wake visible in cycle v gives X by v+1 (<= v+2).
  always_comb if (rst_n) begin
    if (run && enable_r[s] && !trap_s && qs.wreason == WR_LANE && ls.wake) assert (x_valid);
    if (run && enable_r[s] && !trap_s && qs.wreason == WR_FIFO_PULL && !h2t_empty[s])
      assert (x_valid);
  end

  // ---- CORE-10 / DMEM-01/04 ---------------------------------------------------------
  always_comb if (rst_n) begin
    if (x_valid && op == 4'd11)
      assert (dmem_addr == 6'(qs.regs[imem_rdata[8:7]] + {2'b00, imem_rdata[6:1]}));
  end
  always_comb if (rst_n && p_ok && p_load) begin
    assert (sts_now.regs[p_ld_reg] == p_f_val);
  end

  // ---- covers (VER-03) -----------------------------------------------------------------
  always_comb if (rst_n) begin
    cover (x_valid && op == 4'd11 && imem_rdata[11]);         // a store
    cover (p_load);                                           // a load after a store
    cover (trap_s && qs.wreason == WR_LANE);                  // trap ends a wait
    cover (c9_arm[0] && c9_late[0] && x_valid && !s);        // CON-09: handler in v+2
    cover (p_stall);                                          // a credit stall
    cover (p_edge0 && s == 1'b1);                             // edge, then other slot
    cover (req_t0.valid && req_t0.kind == RK_XFER && req_t0.n == 5'd16);
    cover (p_wake_wait1 && x_valid);
    cover (cfg_we);
    cover (sig[1]);
    cover (st_t0.ill);
  end
endmodule
