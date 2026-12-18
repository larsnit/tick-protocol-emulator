// Tick v2 lane: timed queue, bit engine, events, stretch, traps (§7).
// One instance per thread (LANE-01). The timer is tk2_timer.
//
// Structure. One next-state process mirrors the ISS lane (sw/tick/lane2.py,
// Lane.compute) step by step, so that every in-cycle ordering the
// requirements fix (the ISS "EXCEPTION <ID>" points: CON-10, Q-05, Q-09,
// Q-14, Q-08, Q-17, ENG-05, TMR-06) happens in the same order here. Tasks
// named after the ISS methods (q_promote, eng_tick, ...) act on the
// next-state variables `n_*`. Every output to the core is a register
// (LANE-04, SYS-04); lp_drive / lp_oe are the action-cycle register before
// the pad (L_OUT = 1, CON-04).
//
// Absolute cycle numbers in the ISS (drv_q, smp_q, clk_release_at,
// stretch_tick) become relative counters here; they keep counting while the
// lane is frozen (RUN = 0), as the ISS cycle number does.
import tk2_pkg::*;

// Lint waiver: MULTIDRIVEN is reported (tool 5.020) for module variables
// written by tasks called from the one next-state always_comb; there is a
// single writer.
/* verilator lint_off MULTIDRIVEN */
module tk2_lane (
  input  logic                        clk,
  input  logic                        rst_n,
  input  logic [8*tk2_pkg::CFG_BYTES-1:0] cfg,
  input  logic                        cfg_ok,      // enable_ok(cfg), CFG-06
  input  tk2_pkg::lane_req_t          req,
  input  logic                        en_w,        // host ENABLE (before registration)
  input  logic                        en_r,        // registered enable (CORE-12)
  input  logic                        run,
  input  logic                        sig,         // MTS SIG from the other thread
  input  logic                        h2t_empty,
  input  logic                        t2h_full,
  input  logic [tk2_pkg::N_PHYS-1:0]  vis_raw,
  input  logic [tk2_pkg::N_PHYS-1:0]  vis_filt,
  output tk2_pkg::lane_out_t          lout,
  output logic [tk2_pkg::N_LP-1:0]    lp_drive,
  output logic [tk2_pkg::N_LP-1:0]    lp_oe,
  output logic                        gate_open
);

  // ------------------------------------------------------------------------
  // Configuration fields (§9a thread block)
  // ------------------------------------------------------------------------
  logic [11:0] c_pinmap;
  logic [7:0]  c_pinmode;
  logic [3:0]  c_pinidle, c_glitch, c_ev_latch, c_oe_mask;
  logic [1:0]  c_dout, c_din, c_clk, c_tick_pin, c_miss_pol, c_oe_ev;
  logic        c_msb, c_clk_en, c_cpol, c_cpha, c_follow, c_pin_src, c_tick_rise;
  logic [7:0]  c_default;
  logic [19:0] c_per;
  logic [15:0] c_phase;
  logic [6:0]  c_miss_vec, c_arb_vec;
  logic [3:0]  c_smp_dly;
  logic [5:0]  c_drv_dly;
  logic        c_arb_trap;
  logic [3:0][3:0] c_ev_kind;
  logic [3:0][1:0] c_ev_pin, c_ev_qual;
  logic [3:0]      c_ev_trap;
  logic [3:0][6:0] c_ev_vec;

  always_comb begin
    c_pinmap    = {cfg[8*OFF_PINMAP_HI + 4 +: 3], cfg[8*OFF_PINMAP_HI + 0 +: 3],
                   cfg[8*OFF_PINMAP_LO + 4 +: 3], cfg[8*OFF_PINMAP_LO + 0 +: 3]};
    c_pinmode   = cfg[8*OFF_PINMODE +: 8];
    c_pinidle   = cfg[8*OFF_PINIDLE + 0 +: 4];
    c_dout      = cfg[8*OFF_ENGINE + 0 +: 2];
    c_din       = cfg[8*OFF_ENGINE + 2 +: 2];
    c_clk       = cfg[8*OFF_ENGINE + 4 +: 2];
    c_msb       = cfg[8*OFF_ENGINE + 6 +: 1];
    c_clk_en    = cfg[8*OFF_ENGINE + 7 +: 1];
    c_cpol      = cfg[8*OFF_CLKCFG + 0 +: 1];
    c_cpha      = cfg[8*OFF_CLKCFG + 1 +: 1];
    c_follow    = cfg[8*OFF_CLKCFG + 2 +: 1];
    c_pin_src   = cfg[8*OFF_TICK + 0 +: 1];
    c_tick_rise = cfg[8*OFF_TICK + 1 +: 1];
    c_tick_pin  = cfg[8*OFF_TICK + 2 +: 2];
    c_miss_pol  = cfg[8*OFF_MISS + 0 +: 2];
    c_default   = cfg[8*OFF_DEFAULT +: 8];
    c_per       = {cfg[8*OFF_PER_H + 0 +: 4], cfg[8*OFF_PER_M +: 8], cfg[8*OFF_PER_L +: 8]};
    c_phase     = {cfg[8*OFF_PHASE_H +: 8], cfg[8*OFF_PHASE_L +: 8]};
    c_miss_vec  = cfg[8*OFF_MISS_VEC + 0 +: 7];
    c_glitch    = cfg[8*OFF_GLITCH + 0 +: 4];
    c_ev_latch  = cfg[8*OFF_EV_LATCH + 0 +: 4];
    c_smp_dly   = cfg[8*OFF_SMP_DLY + 0 +: 4];
    c_drv_dly   = cfg[8*OFF_DRV_DLY + 0 +: 6];
    c_oe_mask   = cfg[8*OFF_OE_GATE + 0 +: 4];
    c_oe_ev     = cfg[8*OFF_OE_GATE + 4 +: 2];
    c_arb_trap  = cfg[8*OFF_ARB_TRAP + 0 +: 1];
    c_arb_vec   = cfg[8*OFF_ARB_TRAP + 1 +: 7];
    for (int i = 0; i < N_EV; i++) begin
      c_ev_kind[i] = cfg[8*OFF_EV0_CFG + 16*i + 0 +: 4];
      c_ev_pin[i]  = cfg[8*OFF_EV0_CFG + 16*i + 4 +: 2];
      c_ev_qual[i] = cfg[8*OFF_EV0_CFG + 16*i + 6 +: 2];
      c_ev_trap[i] = cfg[8*OFF_EV0_TRAP + 16*i + 0 +: 1];
      c_ev_vec[i]  = cfg[8*OFF_EV0_TRAP + 16*i + 1 +: 7];
    end
  end

  function automatic logic [1:0] lp_mode(input logic [1:0] lp);
    lp_mode = c_pinmode[2*lp +: 2];
  endfunction

  // Visible logical pins (CON-05 path, PinUnit.visible_phys).
  logic [3:0] vis;
  always_comb
    for (int lp = 0; lp < N_LP; lp++)
      vis[lp] = c_glitch[lp] ? vis_filt[c_pinmap[3*lp +: 3]] : vis_raw[c_pinmap[3*lp +: 3]];

  // ------------------------------------------------------------------------
  // State
  // ------------------------------------------------------------------------
  typedef enum logic [2:0] { EK_SET, EK_XFER, EK_IN, EK_WAIT, EK_WAITQ } ekind_e;

  typedef struct packed {
    logic [1:0]  mode;
    logic [4:0]  n_bits;
    logic [7:0]  data;
    logic        msb;
    logic [4:0]  bits_done;
    logic        dflt;       // MISS default job (Q-08)
    logic        lb_valid;   // line_bit known (ENG-08)
    logic        line_bit;
    logic        arb_lost;   // ENG-14
    logic        half;       // engine clock: 0 = next tick leading
    logic [7:0]  sh_out;     // ENG-02 real shift registers
    logic [15:0] sh_in;
  } job_t;

  typedef struct packed {
    logic        v;
    ekind_e      kind;
    logic [3:0]  mask;
    logic [3:0]  val;
    logic        oe;
    logic [1:0]  lp;
    logic [4:0]  wait_mask;
    logic [1:0]  wait_tc;
    job_t        job;
  } entry_t;

  // job references of the delayed actions: the active entry's job, or the
  // detached copy (the job completed while its delayed action was pending).
  typedef enum logic [0:0] { JR_ACTIVE, JR_DETACHED } jref_e;

  // delayed-action timing: `cnt` = due cycle - this cycle; `stale` = the due
  // cycle passed without firing (only while frozen) and never fires.
  typedef struct packed {
    logic        v;
    logic        stale;
    logic [6:0]  cnt;
  } due_t;

  typedef struct packed {
    logic [1:0]  credit;
    logic        enable_rise;
    logic        tick;
    entry_t      inp, active, pending;
    logic        stretching, stretch_pulling;
    logic        save_v, save_drive, save_oe;
    logic [6:0]  stretch_age;          // cycles since the stretch began (sat.)
    logic        cancel_arm;
    logic        miss, overrun, arb;
    logic [15:0] result;
    logic        result_valid;
    logic        int_bit;
    logic        wake;
    logic [4:0]  evf;
    logic [3:0]  ev_pending;
    logic        ev_wait_v;
    logic [3:0]  ev_wait_mask;
    logic [1:0]  ev_wait_tc;
    logic [3:0]  pin_prev;
    logic        trap_req;
    logic [6:0]  trap_vec;
    logic        trap_ev;
    logic        gate_open;
    due_t        drv_due;  logic drv_bit;  jref_e drv_ref;
    due_t        smp_due;  logic smp_rise; logic smp_last; jref_e smp_ref;
    due_t        clk_rel;
    job_t        det;                  // detached job copy
    logic        follow_wait;
  } lane_st_t;

  lane_st_t q, n;   // committed / next
  // Pin drive registers kept outside the struct (Yosys 0.72 task inlining).
  logic [3:0] lpd_q, lpo_q, lpd_n, lpo_n;

  // timer interface
  logic t_running, t_tick_r;
  /* verilator lint_off UNUSEDSIGNAL */
  logic t_running_nxt;   // the lane derives it from its own command
  /* verilator lint_on UNUSEDSIGNAL */
  logic [TIME_W-1:0] t_time;
  logic t_clear, t_hold, t_start, t_stop, t_count, t_resync;

  tk2_timer u_timer (
    .clk, .rst_n, .clear(t_clear), .hold(t_hold), .per_fp(c_per), .phase(c_phase),
    .start(t_start), .stop(t_stop), .count_en(t_count), .resync(t_resync),
    .running(t_running), .running_nxt(t_running_nxt), .time_v(t_time), .tick_r(t_tick_r)
  );

  // ------------------------------------------------------------------------
  // Per-cycle scratch (ISS _Ctx)
  // ------------------------------------------------------------------------
  logic cmd_start, cmd_stop;
  logic x_done_trailing, x_pin_tick, x_in_tick, x_arb_lost_now, x_tick_lead, x_activated;
  logic x_late_v;  logic [6:0] x_late_cnt;   // late_at relative to this cycle
  logic x_waitq_act_now;                     // the active WAIT.Q became active this cycle
  logic x_fresh, x_eng_done;                 // task results (no output arguments)
  logic [3:0] x_pend_set;                    // pending flags before any WAIT consumes (G1-Q2)
  logic [3:0] ev_now, ev_live;
  logic ev_trap_v; logic [1:0] ev_trap_ei;
  logic tick;

  // ------------------------------------------------------------------------
  // Pin helpers
  // ------------------------------------------------------------------------
  task automatic drive_lp(input logic [1:0] lp, input logic bit_v);
    if (lp_mode(lp) != PM_INPUT) begin           // PIN-04
      lpd_n = (lpd_n & ~(4'b0001 << lp)) | ({3'b000, 1'(bit_v)} << lp);
      lpo_n    = (lpo_n & ~(4'b0001 << lp)) | ({3'b000, 1'(1'b1)} << lp);
    end
  endtask

  // Per-LP mode masks (loop-free pin updates; Yosys 0.72 mis-inlines
  // looped struct-member writes followed by nested task reads).
  logic [3:0] lp_in_m, lp_pp_m, lp_od_m;
  always_comb
    for (int i = 0; i < N_LP; i++) begin
      lp_in_m[i] = c_pinmode[2*i +: 2] == PM_INPUT;
      lp_pp_m[i] = c_pinmode[2*i +: 2] == PM_PUSHPULL;
      lp_od_m[i] = c_pinmode[2*i +: 2] == PM_OPENDRAIN;
    end

  task automatic do_set(input logic [3:0] mask, input logic [3:0] val, input logic oe_form);
    logic [3:0] m;
    m = mask & ~lp_in_m;
    if (oe_form) lpo_n = (lpo_n & ~m) | (val & m);
    else begin
      lpd_n = (lpd_n & ~m) | (val & m);
      lpo_n    = lpo_n | m;
    end
  endtask

  task automatic apply_idle();                   // PIN-07
    logic [3:0] dm;
    dm = lp_pp_m | lp_od_m;
    lpd_n = (lpd_n & ~dm) | (c_pinidle[3:0] & dm);
    lpo_n    = lp_pp_m | (lp_od_m & ~c_pinidle[3:0]);
  endtask

  // ------------------------------------------------------------------------
  // Engine (ENG)
  // ------------------------------------------------------------------------
  function automatic job_t job_load(input job_t j);
    job_t r;
    r = j;
    r.sh_in  = '0;
    r.sh_out = j.data;
    if (j.msb && j.n_bits < 5'd8)
      r.sh_out = j.data << (4'd8 - 4'(j.n_bits));   // left-justify: next bit is bit 7
    job_load = r;
  endfunction

  /* verilator lint_off UNUSEDSIGNAL */
  function automatic logic out_bit(input job_t j);
    out_bit = (j.mode == 2'd1) | (j.msb ? j.sh_out[7] : j.sh_out[0]);  // ENG-13: in-jobs drive 1
  endfunction

  function automatic job_t advance(input job_t j);
    job_t r;
    r = j;
    r.sh_out = j.msb ? {j.sh_out[6:0], 1'b0} : {1'b0, j.sh_out[7:1]};
    advance = r;
  endfunction

  function automatic logic [15:0] justify(input job_t j);
    justify = j.msb ? j.sh_in : (j.sh_in >> (5'd16 - j.n_bits));
  endfunction
  /* verilator lint_on UNUSEDSIGNAL */

  // _drive_dout on the active job (ref = active) or the detached copy.
  task automatic drive_dout(input jref_e ref_, input logic bit_in);
    job_t dd_j;
    logic dd_b;
    dd_j = (ref_ == JR_ACTIVE) ? n.active.job : n.det;
    dd_b = dd_j.arb_lost ? 1'b1 : bit_in;                 // ENG-14
    // drive_lp inlined (Yosys 0.72 loses n inside this nested call).
    if (lp_mode(c_dout) != PM_INPUT) begin          // PIN-04
      lpd_n = (lpd_n & ~(4'b0001 << c_dout)) | ({3'b000, 1'(dd_b)} << c_dout);
      if (dd_j.mode != 2'd1) lpo_n = (lpo_n & ~(4'b0001 << c_dout)) | ({3'b000, 1'(1'b1)} << c_dout);  // ENG-13: in-jobs keep OE
    end
    dd_j.lb_valid = 1'b1;
    dd_j.line_bit = dd_b;
    if (ref_ == JR_ACTIVE) n.active.job = dd_j; else n.det = dd_j;
  endtask

  // Engine._drive for the active job.
  task automatic eng_drive();
    logic b;
    b = out_bit(n.active.job);
    if (x_late_v && x_late_cnt != 7'd0) begin           // Q-17 (0.2.7)
      n.drv_due = {1'b1, 1'b0, 7'(x_late_cnt)};
      n.drv_bit = b; n.drv_ref = JR_ACTIVE;
    end else if (x_in_tick && c_drv_dly != 6'd0) begin  // ENG-12
      n.drv_due = {1'b1, 1'b0, 7'({1'b0, c_drv_dly})};
      n.drv_bit = b; n.drv_ref = JR_ACTIVE;
    end else begin
      drive_dout(JR_ACTIVE, b);
    end
  endtask

  logic follow_on;
  assign follow_on = c_follow && c_clk_en && !c_pin_src && c_pinmode[2*c_clk +: 2] == PM_OPENDRAIN;

  // Engine._sample on the active job or the detached copy.
  task automatic do_sample(input jref_e ref_);
    job_t j;
    logic b;
    j = (ref_ == JR_ACTIVE) ? n.active.job : n.det;
    b = vis[c_din];
    if (j.mode == 2'd2 && lp_mode(c_dout) == PM_OPENDRAIN && j.lb_valid && j.line_bit && !b) begin
      n.arb = 1'b1;                                    // ENG-08
      if (!j.arb_lost) begin j.arb_lost = 1'b1; x_arb_lost_now = 1'b1; end
    end
    j.sh_in = j.msb ? {j.sh_in[14:0], b} : {b, j.sh_in[15:1]};
    if (ref_ == JR_ACTIVE) n.active.job = j; else n.det = j;
  endtask

  // Engine.sample for the active job.
  task automatic eng_sample(input logic release_);
    if (release_ && follow_on) begin                 // TMR-11: await the rise
      n.smp_due = {1'b1, 1'b0, 7'('0)};
      n.smp_rise = 1'b1; n.smp_last = 1'b0; n.smp_ref = JR_ACTIVE;
    end else if (x_in_tick && c_smp_dly != 4'd0) begin  // ENG-11
      n.smp_due = {1'b1, 1'b0, 7'({3'b0, c_smp_dly})};
      n.smp_rise = 1'b0; n.smp_last = 1'b0; n.smp_ref = JR_ACTIVE;
    end else begin
      do_sample(JR_ACTIVE);
    end
  endtask

  task automatic finish_xfer(input job_t j);
    if (!j.dflt) begin                                 // Q-08: default registers nothing
      if (n.result_valid) n.overrun = 1'b1;            // ENG-07
      n.result = (j.mode == 2'd0) ? {8'd0, j.data} : justify(j);
      n.result_valid = 1'b1;
    end
  endtask

  // Engine.compute(..., "activate")
  task automatic eng_activate();
    if (c_clk_en && !c_cpha) eng_drive();             // ENG-05
  endtask

  // Engine.compute(..., "late_lead")
  task automatic eng_late_lead();
    if (c_clk_en && c_cpha && !n.active.job.half) begin
      eng_drive();
      if (!c_pin_src) drive_lp(c_clk, !c_cpol);
      n.active.job.half = 1'b1;
    end
  endtask

  // Engine.compute(..., "tick"); returns completion.
  task automatic eng_tick();
    logic samples;
    samples = n.active.job.mode == 2'd1 || n.active.job.mode == 2'd2;
    x_eng_done = 1'b0;
    if (c_clk_en) begin
      if (!n.active.job.half) begin                    // leading tick
        if (c_cpha) eng_drive();
        else if (samples) eng_sample(1'b0);
        if (!c_pin_src) drive_lp(c_clk, !c_cpol);
        n.active.job.half = 1'b1;
      end else begin
        if (c_cpha) begin                              // trailing, CPHA 1: sample, idle
          if (samples) eng_sample(!c_pin_src);
          if (!c_pin_src) drive_lp(c_clk, c_cpol);
          n.active.job = advance(n.active.job);
        end else begin                                 // trailing, CPHA 0: idle, drive next
          if (!c_pin_src) drive_lp(c_clk, c_cpol);
          n.active.job = advance(n.active.job);
          if (n.active.job.bits_done + 5'd1 < n.active.job.n_bits) eng_drive();
        end
        n.active.job.half = 1'b0;
        n.active.job.bits_done = n.active.job.bits_done + 5'd1;
        x_eng_done = n.active.job.bits_done >= n.active.job.n_bits;
      end
    end else begin                                     // single edge (ENG-03)
      if (samples) eng_sample(1'b0);
      eng_drive();
      n.active.job = advance(n.active.job);
      n.active.job.bits_done = n.active.job.bits_done + 5'd1;
      x_eng_done = n.active.job.bits_done >= n.active.job.n_bits;
    end
  endtask

  // ------------------------------------------------------------------------
  // Queue (Q)
  // ------------------------------------------------------------------------
  task automatic q_activate();
    x_activated = 1'b1;
    if (n.active.v && n.active.kind == EK_WAITQ) begin
      x_waitq_act_now = 1'b1;
      if (n.active.wait_tc == 2'd1 || n.active.wait_tc == 2'd3) begin  // Q-15
        cmd_stop = 1'b1; cmd_start = 1'b0;
      end
    end
    if (n.active.v && n.active.kind == EK_XFER) begin  // EXCEPTION ENG-05 (eng_activate inlined)
      if (c_clk_en && !c_cpha) eng_drive();
    end
  endtask

  // The active entry leaves; its job is detached if a delayed action holds it.
  task automatic q_retire_active();
    if (n.active.v && n.active.kind == EK_XFER &&
        ((n.drv_due.v && n.drv_ref == JR_ACTIVE) || (n.smp_due.v && n.smp_ref == JR_ACTIVE))) begin
      n.det = n.active.job;
      if (n.drv_due.v && n.drv_ref == JR_ACTIVE) n.drv_ref = JR_DETACHED;
      if (n.smp_due.v && n.smp_ref == JR_ACTIVE) n.smp_ref = JR_DETACHED;
    end
  endtask

  task automatic q_promote();
    q_retire_active();
    n.active  = n.pending;
    n.pending = '0;
    x_waitq_act_now = 1'b0;
    if (n.active.v) q_activate();
  endtask

  task automatic q_start_stretch();
    if (!n.stretching) begin
      n.stretching      = 1'b1;
      n.stretch_pulling = 1'b0;
      n.save_v          = 1'b1;
      n.save_drive      = lpd_n[c_clk];
      n.save_oe         = lpo_n[c_clk];
      n.stretch_age     = '0;
      x_activated       = 1'b0;
    end
  endtask

  task automatic q_trap(input logic [6:0] vec);
    n.trap_req   = 1'b1;
    n.trap_vec   = vec;
    n.cancel_arm = 1'b1;                               // Q-10: cancel in v+1
  endtask

  task automatic q_inject_default();
    entry_t e;
    e = '0;
    e.v = 1'b1; e.kind = EK_XFER;
    e.job.mode = 2'd0; e.job.n_bits = 5'd8; e.job.data = c_default; e.job.msb = c_msb;
    e.job.dflt = 1'b1;
    e.job = job_load(e.job);
    q_retire_active();
    n.active = e;
    x_waitq_act_now = 1'b0;
    q_activate();
  endtask

  task automatic q_complete_wait(input logic [4:0] fired, input logic [1:0] tc);
    n.evf        = fired;
    n.ev_pending = n.ev_pending & ~fired[3:0];        // EV-04
    n.wake       = 1'b1;
    if (tc == 2'd2) begin cmd_start = 1'b0; cmd_stop = 1'b1; end   // TMR-04: stop wins (G1-5)
    else if (tc == 2'd1) cmd_start = 1'b1;
  endtask

  /* verilator lint_off UNUSEDSIGNAL */
  function automatic entry_t make_entry(input tk2_pkg::lane_req_t r);
    entry_t e;
    e = '0;
    e.v = 1'b1;
    case (r.kind)
      RK_SET:  begin e.kind = EK_SET; e.mask = r.mask[3:0]; e.val = r.val; e.oe = r.oe; end
      RK_IN:   begin e.kind = EK_IN; e.lp = r.lp; end
      RK_XFER: begin
        e.kind = EK_XFER;
        e.job.mode = r.mode; e.job.n_bits = r.n; e.job.data = r.data; e.job.msb = c_msb;
        e.job = job_load(e.job);
      end
      RK_WAITQ: begin e.kind = EK_WAITQ; e.wait_mask = {1'b0, r.wait_mask[3:0]}; e.wait_tc = r.wait_tc; end
      default: begin e.kind = EK_WAIT; e.wait_mask = r.wait_mask; e.wait_tc = r.wait_tc; end
    endcase
    make_entry = e;
  endfunction
  /* verilator lint_on UNUSEDSIGNAL */

  task automatic q_consume_active();
    case (n.active.kind)
      EK_SET: begin
        do_set(n.active.mask, n.active.val, n.active.oe);
        q_promote();
      end
      EK_IN: begin
        n.int_bit = vis[n.active.lp];
        n.wake    = 1'b1;
        q_promote();
      end
      EK_XFER: begin
        eng_tick();
        if (x_eng_done) begin
          x_done_trailing = c_clk_en;
          if (n.smp_due.v && n.smp_ref == JR_ACTIVE) n.smp_last = 1'b1;  // ENG-11
          else finish_xfer(n.active.job);
          q_promote();
        end
      end
      default: begin                                   // tick-WAIT (Q-09)
        q_complete_wait(5'h10 | {1'b0, n.active.wait_mask[3:0] & ev_now},
                        n.active.wait_tc);             // EXCEPTION Q-09
        q_promote();
      end
    endcase
  endtask


  task automatic q_waitq_complete();
    logic [1:0] tc;
    if (n.active.v && n.active.kind == EK_WAITQ && !x_waitq_act_now &&
        (n.active.wait_mask[3:0] & ev_live) != 4'd0) begin   // Q-13
      tc = n.active.wait_tc;
      q_promote();                                    // EXCEPTION Q-14
      if (tc == 2'd1) begin cmd_stop = 1'b0; cmd_start = 1'b1; end
      else if (tc == 2'd2) begin cmd_start = 1'b0; cmd_stop = 1'b1; end
      else if (n.active.v && n.active.kind != EK_WAITQ && !t_running && !cmd_stop)
        cmd_start = 1'b1;   // Q-15 (a same-cycle stop, e.g. WAIT ..., idle at entry, wins as in CON-12)
      // G1-5 (TMR-04, Q-15): a WAIT.Q that becomes active here applies its
      // activation stop last.
      if (n.active.v && n.active.kind == EK_WAITQ &&
          (n.active.wait_tc == 2'd1 || n.active.wait_tc == 2'd3)) begin
        cmd_start = 1'b0; cmd_stop = 1'b1;
      end
    end
  endtask

  task automatic q_place(input entry_t e, input logic fresh_in);
    logic behind_waitq;
    behind_waitq = e.kind == EK_WAITQ ||
                   (n.active.v && n.active.kind == EK_WAITQ) ||
                   (n.pending.v && n.pending.kind == EK_WAITQ);
    if (!n.active.v) begin                             // EXCEPTION Q-05
      n.active = e;
      x_waitq_act_now = 1'b0;
      q_activate();
    end else if (!n.pending.v) begin
      n.pending = e;
    end else begin
      n.inp = e;
    end
    x_fresh = x_fresh || (fresh_in && !behind_waitq);
  endtask

  task automatic q_event_scan();
    logic again;
    again = 1'b1;
    for (int k = 0; k < 2; k++) begin
      if (again) begin
        again = 1'b0;
        if (n.active.v && n.active.kind == EK_WAIT && (n.active.wait_mask[3:0] & ev_now) != 4'd0) begin
          q_complete_wait({1'b0, n.active.wait_mask[3:0] & ev_now}, n.active.wait_tc);
          q_promote();
          again = 1'b1;
        end else if (n.pending.v && n.pending.kind == EK_WAIT &&
                     (n.pending.wait_mask[3:0] & ev_now) != 4'd0) begin
          logic [3:0] pm;
          logic [1:0] ptc;
          pm = n.pending.wait_mask[3:0];
          ptc = n.pending.wait_tc;
          n.pending = '0;
          q_complete_wait({1'b0, pm & ev_now}, ptc);
        end
      end
    end
  endtask

  task automatic q_compute(input logic req_ok);
    logic   running_prev;
    entry_t held;
    running_prev = t_running;
    n.tick = tick;
    x_in_tick = tick;
    if (tick) begin
      if (n.active.v && n.active.kind == EK_WAITQ) begin
        // Q-12: a tick is neither consumed nor MISS while WAIT.Q is active
      end else if (n.active.v) begin
        q_consume_active();
      end else if (running_prev) begin
        n.miss = 1'b1;                                  // CON-11
        if (c_miss_pol == MP_TRAP) q_trap(c_miss_vec);
        else if (c_miss_pol == MP_DEFAULT || c_miss_pol == MP_STRETCH) begin
          if (!c_clk_en || (c_cpha && (!c_pin_src || x_tick_lead))) begin  // dry tick
            if (c_miss_pol == MP_DEFAULT) begin
              q_inject_default();
              q_consume_active();
            end else q_start_stretch();
          end
        end
      end
    end
    x_in_tick = 1'b0;
    q_waitq_complete();

    // Accept (CON-02): a held input-register entry first, then the request.
    x_fresh = 1'b0;
    if (n.inp.v) begin
      held  = n.inp;
      n.inp = '0;
      q_place(held, 1'b0);
    end
    if (req_ok && req.valid && req.timed &&
        (req.kind == RK_SET || req.kind == RK_XFER || req.kind == RK_IN ||
         req.kind == RK_WAIT || req.kind == RK_WAITQ))
      q_place(make_entry(req), 1'b1);
    if (x_fresh && !running_prev && !cmd_stop) cmd_start = 1'b1;   // CON-12, TMR-09

    q_event_scan();

    // EXCEPTION Q-08: CPHA = 0 dry point.
    if (x_done_trailing && !n.active.v && c_clk_en && !c_cpha &&
        (c_miss_pol == MP_DEFAULT || c_miss_pol == MP_STRETCH)) begin
      n.miss = 1'b1;
      if (c_miss_pol == MP_DEFAULT) begin
        x_in_tick = 1'b1;
        q_inject_default();
        x_in_tick = 1'b0;
      end else q_start_stretch();
    end
  endtask

  // ------------------------------------------------------------------------
  // Events (EV)
  // ------------------------------------------------------------------------
  function automatic logic ev_active(input int ei);
    logic [3:0] k;
    logic now_v, prev_v, qual_v;
    k = c_ev_kind[ei];
    now_v  = vis[c_ev_pin[ei]];
    prev_v = q.pin_prev[c_ev_pin[ei]];
    qual_v = vis[c_ev_qual[ei]];
    case (k)
      4'd0: ev_active = !now_v;
      4'd1: ev_active = now_v;
      4'd2: ev_active = !prev_v && now_v;
      4'd3: ev_active = prev_v && !now_v;
      4'd4: ev_active = qual_v && prev_v && !now_v;
      4'd5: ev_active = qual_v && !prev_v && now_v;
      4'd6: ev_active = !h2t_empty;
      4'd7: ev_active = !t2h_full;
      4'd8: ev_active = sig;
      default: ev_active = 1'b0;
    endcase
  endfunction

  task automatic ev_compute(input logic req_ok);
    logic [3:0] pend, clr, fired;
    logic entry_stop, comp_start, comp_stop, found;
    clr = (req_ok && req.valid && req.kind == RK_EVCLR) ? req.mask[3:0] : 4'd0;
    pend = q.ev_pending & ~clr;                        // clear first, then set (EV-05)
    ev_now = '0; ev_live = '0;
    for (int ei = 0; ei < N_EV; ei++) begin
      logic act, latched;
      act = ev_active(ei);
      if (act) ev_live[ei] = 1'b1;
      latched = (c_ev_latch[ei] && c_ev_kind[ei] >= 4'd2 && c_ev_kind[ei] <= 4'd5) ||
                c_ev_kind[ei] == 4'd8;
      if (latched) begin
        if (act) pend[ei] = 1'b1;
        if (pend[ei]) ev_now[ei] = 1'b1;
      end else if (act) ev_now[ei] = 1'b1;
    end
    n.ev_pending = pend;
    x_pend_set = pend;

    // EV-06 / EV-07: lowest-index trap on the live event.
    ev_trap_v = 1'b0; ev_trap_ei = '0; found = 1'b0;
    for (int ei = 0; ei < N_EV; ei++) begin
      if (!found && c_ev_trap[ei] && ev_live[ei] && !(q.enable_rise && c_ev_kind[ei] < 4'd6)) begin
        found = 1'b1; ev_trap_v = 1'b1; ev_trap_ei = 2'(ei);
      end
    end

    // Plain event WAIT: wait setup, not a queue entry.
    entry_stop = 1'b0;
    if (req_ok && req.valid && req.kind == RK_WAIT && !req.wait_mask[4]) begin
      n.ev_wait_v = 1'b1; n.ev_wait_mask = req.wait_mask[3:0]; n.ev_wait_tc = req.wait_tc;
      n.wake = 1'b0;
      entry_stop = req.wait_tc == 2'd1 || req.wait_tc == 2'd3;   // TMR-03
    end
    comp_start = 1'b0; comp_stop = 1'b0;
    if (n.ev_wait_v) begin
      fired = n.ev_wait_mask & ev_now;
      if (fired != 4'd0) begin
        n.evf = {1'b0, fired};
        n.ev_pending = n.ev_pending & ~fired;
        n.wake = 1'b1;
        n.ev_wait_v = 1'b0;
        comp_start = n.ev_wait_tc == 2'd1;
        comp_stop  = n.ev_wait_tc == 2'd2;
      end
    end
    if (comp_start) cmd_start = 1'b1;                  // EXCEPTION CON-10
    else if (entry_stop || comp_stop) cmd_stop = 1'b1;
  endtask

  // ------------------------------------------------------------------------
  // Stretch (Q-08, Q-17, PIN-09)
  // ------------------------------------------------------------------------
  task automatic do_stretch();
    logic [6:0] late;
    if (n.stretching) begin
      if (x_activated || !(cmd_stop ? 1'b0 : (cmd_start ? 1'b1 : t_running))) begin  // EXCEPTION Q-17
        // data_at = max(c, stretch_tick + d) -> late = data_at - c
        late = 7'd0;
        if (x_activated && c_drv_dly != 6'd0 && {1'b0, c_drv_dly} > n.stretch_age)
          late = {1'b0, c_drv_dly} - n.stretch_age;
        if (late != 7'd0 && n.save_v && !n.stretch_pulling &&
            lp_mode(c_clk) == PM_OPENDRAIN && !vis[c_clk]) begin
          lpd_n = (lpd_n & ~(4'b0001 << 2'(c_clk))) | ({3'b000, 1'(1'b0)} << 2'(c_clk)); lpo_n = (lpo_n & ~(4'b0001 << 2'(c_clk))) | ({3'b000, 1'(1'b1)} << 2'(c_clk));
          n.stretch_pulling = 1'b1;
        end
        if (late != 7'd0) begin x_late_v = 1'b1; x_late_cnt = late; end
        if (x_activated && c_drv_dly != 6'd0 && n.stretch_pulling && n.save_v) begin
          n.clk_rel = {1'b1, 1'b0, 7'(late + {1'b0, c_drv_dly})};
        end else if (n.stretch_pulling && n.save_v) begin
          lpd_n = (lpd_n & ~(4'b0001 << 2'(c_clk))) | ({3'b000, 1'(n.save_drive)} << 2'(c_clk)); lpo_n = (lpo_n & ~(4'b0001 << 2'(c_clk))) | ({3'b000, 1'(n.save_oe)} << 2'(c_clk));
        end
        n.stretching = 1'b0;
        n.stretch_pulling = 1'b0;
        if (!n.clk_rel.v) n.save_v = 1'b0;
        if (x_activated && n.active.v && n.active.kind == EK_XFER) eng_late_lead();
        x_late_v = 1'b0;
      end else if (lp_mode(c_clk) == PM_OPENDRAIN && (n.stretch_pulling || !vis[c_clk])) begin
        lpd_n = (lpd_n & ~(4'b0001 << 2'(c_clk))) | ({3'b000, 1'(1'b0)} << 2'(c_clk));                      // never pull while visible high
        lpo_n    = (lpo_n & ~(4'b0001 << 2'(c_clk))) | ({3'b000, 1'(1'b1)} << 2'(c_clk));
        n.stretch_pulling = 1'b1;
      end
    end
  endtask

  // ------------------------------------------------------------------------
  // Delayed actions due in this cycle (ENG-11, ENG-12, Q-17, TMR-11)
  // ------------------------------------------------------------------------
  task automatic scheduled();
    if (n.drv_due.v && !n.drv_due.stale && n.drv_due.cnt == 7'd0) begin
      drive_dout(n.drv_ref, n.drv_bit);
      n.drv_due = '0;
    end
    if (n.clk_rel.v && !n.clk_rel.stale && n.clk_rel.cnt == 7'd0) begin
      if (n.save_v) begin lpd_n = (lpd_n & ~(4'b0001 << 2'(c_clk))) | ({3'b000, 1'(n.save_drive)} << 2'(c_clk)); lpo_n = (lpo_n & ~(4'b0001 << 2'(c_clk))) | ({3'b000, 1'(n.save_oe)} << 2'(c_clk)); end
      n.save_v  = 1'b0;
      n.clk_rel = '0;
    end else if (n.clk_rel.v && !n.clk_rel.stale) begin
      lpd_n = (lpd_n & ~(4'b0001 << 2'(c_clk))) | ({3'b000, 1'(1'b0)} << 2'(c_clk)); lpo_n = (lpo_n & ~(4'b0001 << 2'(c_clk))) | ({3'b000, 1'(1'b1)} << 2'(c_clk));   // still holding (Q-17)
    end
    if (n.smp_due.v) begin
      if (n.smp_rise && q.follow_wait && vis[c_clk]) begin   // TMR-11: rise + SMP_DLY
        n.smp_rise = 1'b0;
        n.smp_due.stale = 1'b0;
        n.smp_due.cnt = {3'b0, c_smp_dly};
      end
      if (!n.smp_rise && !n.smp_due.stale && n.smp_due.cnt == 7'd0) begin
        jref_e r;
        logic  last;
        r = n.smp_ref; last = n.smp_last;
        n.smp_due = '0; n.smp_rise = 1'b0; n.smp_last = 1'b0;
        do_sample(r);
        if (last) finish_xfer(r == JR_ACTIVE ? n.active.job : n.det);
      end
    end
  endtask

  // Count every delayed action one cycle on (also while frozen).
  function automatic due_t due_age(input due_t d);
    due_t r;
    r = d;
    if (d.v && !d.stale) begin
      if (d.cnt == 7'd0) r.stale = 1'b1; else r.cnt = d.cnt - 7'd1;
    end
    due_age = r;
  endfunction

  task automatic clear_queue();                        // Lane._clear_queue
    q_retire_active();
    n.inp = '0; n.active = '0; n.pending = '0;
    n.ev_wait_v = 1'b0;
    n.stretching = 1'b0; n.stretch_pulling = 1'b0; n.save_v = 1'b0;
    n.cancel_arm = 1'b0;
    n.credit = 2'd3;
    n.drv_due = '0; n.smp_due = '0; n.smp_rise = 1'b0; n.smp_last = 1'b0;
    n.clk_rel = '0;
    n.follow_wait = 1'b0;
    t_stop = 1'b1;
  endtask

  // ------------------------------------------------------------------------
  // Lane.compute
  // ------------------------------------------------------------------------
  logic tick_pin_edge, tick_pin_lead;
  always_comb begin
    logic [1:0] tlp;
    tlp = c_clk_en ? c_clk : c_tick_pin;
    if (c_clk_en) tick_pin_edge = vis[tlp] != q.pin_prev[tlp];
    else if (c_tick_rise) tick_pin_edge = !q.pin_prev[tlp] && vis[tlp];
    else tick_pin_edge = q.pin_prev[tlp] && !vis[tlp];
    tick_pin_lead = vis[tlp] == !c_cpol;
  end

  always_comb begin
    logic resync;
    n = q;
    lpd_n = lpd_q;
    lpo_n = lpo_q;
    cmd_start = 1'b0; cmd_stop = 1'b0;
    x_done_trailing = 1'b0; x_pin_tick = 1'b0; x_in_tick = 1'b0; x_arb_lost_now = 1'b0;
    x_tick_lead = 1'b1; x_activated = 1'b0; x_late_v = 1'b0; x_late_cnt = '0;
    x_fresh = 1'b0; x_eng_done = 1'b0; x_pend_set = '0;
    x_waitq_act_now = 1'b0;
    ev_now = '0; ev_live = '0; ev_trap_v = 1'b0; ev_trap_ei = '0;
    t_clear = 1'b0; t_hold = 1'b0; t_start = 1'b0; t_stop = 1'b0; t_count = 1'b0; t_resync = 1'b0;
    tick = 1'b0; resync = 1'b0;

    n.enable_rise = 1'b0;
    n.tick        = 1'b0;
    n.trap_req    = 1'b0;
    n.trap_ev     = 1'b0;
    n.pin_prev    = vis;                               // history follows the visible level
    // Delayed-action counters hold "due cycle - this cycle" while computing;
    // they are advanced to the next cycle at the end (every path).

    if (en_w && !en_r && cfg_ok) begin
      // CORE-12: lane reset + idle drive on enable rising.
      n = '0;
      n.credit = 2'd3;
      lpd_n = 4'hF;
      n.gate_open = 1'b1;
      n.pin_prev = vis;
      n.enable_rise = 1'b1;
      apply_idle();
      t_clear = 1'b1;
    end else if (!en_r) begin
      clear_queue();                                   // TMR-03, Q-10
      n.wake = 1'b0;
      lpo_n = '0;
    end else if (!run) begin
      // Lane frozen, its OE state kept: the pin unit gates every OE with RUN
      // (PIN-06), so idle drive from an enable while RUN = 0 survives (PIN-07).
      t_hold = 1'b1;
    end else if (q.cancel_arm) begin
      clear_queue();                                   // Q-10: cancel beats accept
      apply_idle();
    end else begin

      if (req.valid) begin                             // untimed requests (CON-02)
        if (req.kind == RK_SET && !req.timed) do_set(req.mask[3:0], req.val, req.oe);
        else if (req.kind == RK_RX_TAKE) n.result_valid = 1'b0;
        else if (req.kind == RK_ERR_CLR) begin
          if (req.mask[0]) n.miss = 1'b0;
          if (req.mask[2]) n.overrun = 1'b0;
          if (req.mask[3]) n.arb = 1'b0;
        end
        if (req.kind == RK_IN || req.kind == RK_WAIT) n.wake = 1'b0;
      end

      scheduled();

      if (c_pin_src) begin
        x_pin_tick  = tick_pin_edge;                   // EXCEPTION TMR-06
        x_tick_lead = tick_pin_lead;
      end
      tick = c_pin_src ? x_pin_tick : t_tick_r;        // TMR-05 / TMR-06

      ev_compute(1'b1);
      q_compute(1'b1);

      if (x_arb_lost_now && c_arb_trap && !n.trap_req) q_trap(c_arb_vec);   // ENG-14
      if (ev_trap_v) begin                             // EV-06: event traps win
        q_trap(c_ev_vec[ev_trap_ei]);
        n.trap_ev = 1'b1;
        n.evf = 5'(1) << ev_trap_ei;
        n.ev_pending = x_pend_set & ~(4'b0001 << ev_trap_ei);   // G1-Q2 (EV-05): a same-cycle WAIT consumes nothing
      end

      // TMR-11 clock follow.
      if (follow_on) begin
        if (q.follow_wait && vis[c_clk]) begin n.follow_wait = 1'b0; resync = 1'b1; end
        if (n.tick && !lpd_q[c_clk] && lpo_q[c_clk] && lpd_n[c_clk]) n.follow_wait = 1'b1;
      end
      t_start  = cmd_start;
      t_stop   = cmd_stop;
      t_resync = resync;
      t_count  = !c_pin_src && !(n.follow_wait && !resync);

      do_stretch();

      if (c_oe_mask != 4'd0)                           // PIN-08, registered
        n.gate_open = vis[c_ev_pin[c_oe_ev]] == (c_ev_kind[c_oe_ev] == 4'd1);
      n.credit = 2'd3 - 2'(n.inp.v) - 2'(n.active.v) - 2'(n.pending.v);

    end
    // Advance the delayed-action counters to the next cycle (also while frozen,
    // as the ISS cycle number advances). One that was due and did not fire
    // becomes stale and never fires (ISS: an absolute cycle in the past).
    n.drv_due = due_age(n.drv_due);
    if (!n.smp_rise) n.smp_due = due_age(n.smp_due);
    n.clk_rel = due_age(n.clk_rel);
    n.stretch_age = (n.stretch_age == 7'h7F) ? n.stretch_age : n.stretch_age + 7'd1;
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      q <= '0;
      lpo_q <= 4'h0;
      q.credit <= 2'd3;
      lpd_q <= 4'hF;
      q.pin_prev <= 4'hF;
      q.gate_open <= 1'b1;
    end else begin
      q <= n;
      lpd_q <= lpd_n;
      lpo_q <= lpo_n;
    end
  end

  // Outputs (all registers, LANE-04).
  always_comb begin
    lout              = '0;
    lout.credit       = q.credit;
    lout.wake         = q.wake;
    lout.evf          = q.evf;
    lout.int_bit      = q.int_bit;
    lout.result_valid = q.result_valid;
    lout.result       = q.result;
    lout.miss         = q.miss;
    lout.overrun      = q.overrun;
    lout.arb          = q.arb;
    lout.trap_req     = q.trap_req;
    lout.trap_vec     = q.trap_vec;
    lout.trap_ev      = q.trap_ev;
    lout.time_v       = t_time;
    lout.tick         = q.tick;
    lout.ev_pending   = q.ev_pending;
  end
  assign lp_drive  = lpd_q;
  assign lp_oe     = lpo_q;
  assign gate_open = q.gate_open;

endmodule
/* verilator lint_on MULTIDRIVEN */
