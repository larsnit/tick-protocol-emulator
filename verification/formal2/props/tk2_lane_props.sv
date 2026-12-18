// Formal properties of one lane (G1-5): CON-03, CON-10, CON-11, Q-04/05/06,
// Q-10, Q-12/13, Q-17, TMR-03/04, TMR-11, EV-04/05/06, ENG-05/13/14, and the
// stretch rules of Q-08. Written from requirements 0.2.8 §3/§7; where the text
// leaves a detail open the ISS (sw/tick/lane2.py) decides and the line says so.
//
// The lane is proved under the core's promises (lane_assume, AS_ASSERT = 0).
// Properties read the lane's state through hierarchical references (dut.q is
// the committed state, dut.n the next state of this cycle); entry kinds are
// the tk2_lane encoding: SET 0, XFER 1, IN 2, WAIT 3, WAIT.Q 4.
//
// Scope of the bounded proof (BMC, see tk2_lane.sby): the configuration is
// constant over the trace and PER, PHASE, SMP_DLY, DRV_DLY are small so that
// ticks come every 1-3 cycles. Everything else (pins, events, requests within
// lane_assume, enable, RUN) is free.
import tk2_pkg::*;

module tk2_lane_ftop (
  input logic                         clk,
  input logic                         rst_n,
  input logic [8*tk2_pkg::CFG_BYTES-1:0] cfg,
  input tk2_pkg::lane_req_t           req,
  input logic                         en_w,
  input logic                         run,
  input logic                         sig,
  input logic                         h2t_empty,
  input logic                         t2h_full,
  input logic [tk2_pkg::N_PHYS-1:0]   vis_raw,
  input logic [tk2_pkg::N_PHYS-1:0]   vis_filt
);
  localparam logic [2:0] K_SET = 3'd0, K_XFER = 3'd1, K_IN = 3'd2, K_WAIT = 3'd3, K_WAITQ = 3'd4;

  logic cfg_ok, en_r;
  tk2_pkg::lane_out_t lout;
  logic [N_LP-1:0] lp_drive, lp_oe;
  logic gate_open;

  tk2_cfgcheck u_chk (.cfg, .ok(cfg_ok));
  tk2_lane dut (.clk, .rst_n, .cfg, .cfg_ok, .req, .en_w, .en_r, .run, .sig,
                .h2t_empty, .t2h_full, .vis_raw, .vis_filt, .lout, .lp_drive, .lp_oe,
                .gate_open);

  // ---- environment ---------------------------------------------------------
  logic past_ok = 1'b0;
  always_ff @(posedge clk) past_ok <= 1'b1;
  always_comb assume (rst_n == past_ok);   // one reset, in the first cycle

  // CORE-12: the enable seen by the lane is the host enable, registered.
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) en_r <= 1'b0; else en_r <= en_w && (en_r || cfg_ok);

  // Configuration constant over the trace (CFG-03: written while disabled).
  logic [8*CFG_BYTES-1:0] cfg_p;
  always_ff @(posedge clk) cfg_p <= cfg;
  always_ff @(posedge clk) if (past_ok) assume (cfg == cfg_p);

  // Bounded scope: fast ticks, short delays.
  always_comb begin
    assume (dut.c_per >= 20'd16 && dut.c_per <= 20'd47);
    assume (dut.c_phase <= 16'd2);
    assume (dut.c_smp_dly <= 4'd2);
    assume (dut.c_drv_dly <= 6'd2);
    // G1-Q5: enable_ok does not reject STRETCH with CLK_LP = DOUT when the
    // engine clock is off; the stretch then drives DOUT. Excluded until ruled.
    assume (!(dut.c_miss_pol == MP_STRETCH && dut.c_clk == dut.c_dout));
  end

  lane_assume #(.AS_ASSERT(1'b0)) u_as (
    .clk, .rst_n, .req, .enable_r(en_r), .credit(lout.credit), .wake(lout.wake),
    .trap_req(lout.trap_req));

  // ---- helpers ---------------------------------------------------------------
  // A normal cycle: enabled, running, no cancel in progress (Lane.compute's
  // main branch).
  logic norm;
  assign norm = rst_n && en_r && run && !dut.q.cancel_arm;
  // A cancel cycle: disable, or the cycle after a trap (Q-10).
  logic cancel;
  assign cancel = rst_n && !(en_w && !en_r && cfg_ok) && (!en_r || (run && dut.q.cancel_arm));

  function automatic logic nw(input logic v, input logic [2:0] k);
    nw = v && (k == K_SET || k == K_XFER || k == K_IN);
  endfunction
  logic [1:0] cnt_q, cnt_n;
  assign cnt_q = 2'(nw(dut.q.inp.v, dut.q.inp.kind)) + 2'(nw(dut.q.pending.v, dut.q.pending.kind))
               + 2'(nw(dut.q.active.v, dut.q.active.kind));
  assign cnt_n = 2'(nw(dut.n.inp.v, dut.n.inp.kind)) + 2'(nw(dut.n.pending.v, dut.n.pending.kind))
               + 2'(nw(dut.n.active.v, dut.n.active.kind));
  logic acc_timed, acc_nw;
  assign acc_timed = norm && req.valid && req.timed;
  assign acc_nw = acc_timed && (req.kind == RK_SET || req.kind == RK_XFER || req.kind == RK_IN);
  logic untimed_set;
  assign untimed_set = req.valid && req.kind == RK_SET && !req.timed;

  logic tick;
  assign tick = dut.tick;
  logic [1:0] dout, clkp;
  assign dout = dut.c_dout;
  assign clkp = dut.c_clk;

  // The active entry at the start of the cycle and after it.
  logic a_q_xfer, a_n_xfer, a_n_fresh;
  assign a_q_xfer = dut.q.active.v && dut.q.active.kind == K_XFER;
  assign a_n_xfer = dut.n.active.v && dut.n.active.kind == K_XFER;
  assign a_n_fresh = dut.n.active.job.bits_done == 5'd0 && !dut.n.active.job.half;

  // ---- Q-06: invariants ----------------------------------------------------
  always_comb if (rst_n) begin
    assert (!dut.q.pending.v || dut.q.active.v);                     // pending => active
    assert (!dut.q.inp.v || (dut.q.pending.v && lout.credit == 2'd0)); // input reg full => credit full
    assert (lout.credit == 2'd3 - 2'(dut.q.inp.v) - 2'(dut.q.active.v) - 2'(dut.q.pending.v));
  end

  // ---- CON-03: tick order ----------------------------------------------------
  // Ops leave the queue only by consuming a tick, at most one per tick; no
  // entry appears except by acceptance or the DEFAULT job on a tick.
  always_comb if (norm) begin
    assert (3'(cnt_n) + 3'(tick) >= 3'(cnt_q) + 3'(acc_nw));          // no stranded post, <= 1 per tick
    assert (3'(cnt_n) <= 3'(cnt_q) + 3'(acc_nw) + 3'(tick));
    // An op accepted in cycle a never consumes a tick in a cycle <= a: an
    // entry arriving in an empty queue is untouched by this cycle's tick.
    // Exception, Q-17 over CON-03: a stretch that ends by activation (also one
    // that begins on this cycle's dry tick) gives the missed tick's lead to the
    // new job on purpose. Spec wording to align (report, G1-Q3).
    if (!dut.q.active.v && a_n_xfer && !dut.n.active.job.dflt && !dut.q.stretching &&
        !(dut.c_miss_pol == MP_STRETCH && tick))
      assert (a_n_fresh);
    // One tick per op: the entry promoted when the active job completes on
    // this tick is untouched by it.
    if (tick && a_q_xfer && dut.x_eng_done && a_n_xfer) assert (a_n_fresh);
  end

  // ---- Q-04: no lost ticks; Q-05 / ENG-06: no gaps ---------------------------
  always_comb if (norm && tick && dut.q.active.v && dut.q.active.kind != K_WAITQ) begin
    // consumed: a SET.T / IN.T leaves, an XFER advances or leaves, a tick-WAIT
    // completes with EVF.TICK (Q-09)
    if (dut.q.active.kind == K_SET || dut.q.active.kind == K_IN)
      assert (3'(cnt_n) + 3'd1 == 3'(cnt_q) + 3'(acc_nw));
    if (dut.q.active.kind == K_XFER)
      assert (3'(cnt_n) + 3'd1 == 3'(cnt_q) + 3'(acc_nw) ||
              dut.n.active.job.half != dut.q.active.job.half ||
              dut.n.active.job.bits_done != dut.q.active.job.bits_done);
    if (dut.q.active.kind == K_WAIT) assert (dut.n.wake && (dut.n.evf[4] || dut.n.trap_ev));  // EV-06: EVF = trap winner
    // (an accepted or pending WAIT may complete at once on a visible event, Q-09)
    if (nw(dut.q.pending.v, dut.q.pending.kind) || acc_nw) assert (dut.n.active.v);
  end

  // ---- CON-11 / Q-07: MISS iff a running timer ticks with no active entry -----
  always_comb if (norm) begin
    if (tick && dut.t_running && !dut.q.active.v) assert (dut.n.miss);
    // (or the CPHA = 0 dry point: the trailing tick that completes the last job, Q-08)
    if (!dut.q.miss && dut.n.miss)
      assert (tick && (!dut.q.active.v || (dut.x_done_trailing && !dut.c_cpha &&
              (dut.c_miss_pol == MP_DEFAULT || dut.c_miss_pol == MP_STRETCH))));
  end

  // ---- Q-08: CPHA = 0 dry point is the trailing tick that completes the last job
  always_comb if (norm && tick && dut.x_done_trailing && !dut.n.active.v && dut.c_clk_en &&
                  !dut.c_cpha && (dut.c_miss_pol == MP_DEFAULT || dut.c_miss_pol == MP_STRETCH))
    assert (dut.n.miss && (dut.c_miss_pol == MP_DEFAULT || dut.n.stretching ||
            !(dut.t_stop ? 1'b0 : (dut.t_start ? 1'b1 : dut.t_running))));  // Q-17: a stopped timer ends it at once

  // ---- Q-12: while a WAIT.Q is active, a tick is neither consumed nor MISS ----
  always_comb if (norm && tick && dut.q.active.v && dut.q.active.kind == K_WAITQ)
    assert (dut.q.miss || !dut.n.miss);

  // ---- Q-13: WAIT.Q completes only on a live masked edge (not a latched flag) -
  always_comb if (norm && dut.q.active.v && dut.q.active.kind == K_WAITQ &&
                  !(dut.n.active.v && dut.n.active == dut.q.active))
    assert ((dut.q.active.wait_mask[3:0] & dut.ev_live) != 4'd0);

  // ---- Q-10: cancel clears everything in v+1, beats accept, never starts the timer
  logic cancel_p;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) cancel_p <= 1'b0; else cancel_p <= cancel;
  always_comb if (rst_n && cancel_p) begin
    assert (!dut.q.inp.v && !dut.q.active.v && !dut.q.pending.v);
    assert (!dut.t_running);                                          // TMR-03: cancel stops
  end
  always_comb if (cancel) assert (!dut.t_start);

  // ---- TMR-03 / TMR-04 ---------------------------------------------------------
  // A running timer is restarted only by a re-arm (CON-10, Q-15): some WAIT
  // with tc = rearm completes in this cycle.
  logic rearm_src;
  assign rearm_src =
      (dut.q.ev_wait_v && dut.q.ev_wait_tc == 2'd1) ||
      (req.valid && req.kind == RK_WAIT && req.wait_tc == 2'd1) ||
      (dut.q.active.v && (dut.q.active.kind == K_WAIT || dut.q.active.kind == K_WAITQ) &&
       dut.q.active.wait_tc == 2'd1) ||
      (dut.q.pending.v && (dut.q.pending.kind == K_WAIT || dut.q.pending.kind == K_WAITQ) &&
       dut.q.pending.wait_tc == 2'd1);
  always_comb if (rst_n) begin
    assert (!(dut.t_start && dut.t_stop));                            // TMR-04
    assert (!dut.t_start || !dut.t_running || dut.c_pin_src || rearm_src);
  end

  // ---- CON-10: WAIT ..., rearm re-arms the timer in the cycle the event is visible
  always_comb if (norm && dut.q.ev_wait_v && !dut.n.ev_wait_v && dut.n.wake &&
                  dut.q.ev_wait_tc == 2'd1 && !(req.valid && req.kind == RK_WAIT) &&
                  // G1-Q4: a WAIT.Q completing or becoming active in the same
                  // cycle also commands the timer (ISS: the WAIT.Q wins); open.
                  !(dut.q.active.v && dut.q.active.kind == K_WAITQ) &&
                  !(dut.n.active.v && dut.n.active.kind == K_WAITQ))
    assert (dut.t_start);

  // ---- CON-12: a timed op accepted with the timer stopped starts it ---------
  // (not behind a WAIT.Q, Q-15; not with tc = stop/idle/rearm at a wait entry)
  always_comb if (norm && acc_timed && !dut.t_running && !dut.c_pin_src &&
                  req.kind != RK_WAITQ && !(req.kind == RK_WAIT) &&
                  !(dut.q.active.v && dut.q.active.kind == K_WAITQ) &&
                  !(dut.q.pending.v && dut.q.pending.kind == K_WAITQ) &&
                  !dut.cmd_stop && !dut.n.trap_req)
    assert (dut.t_start);

  // ---- EV-04 / EV-05: no latched edge and no SIG is lost -------------------
  genvar g;
  generate for (g = 0; g < N_EV; g++) begin : g_ev
    logic latched, consumed;
    assign latched = (dut.c_ev_latch[g] && dut.c_ev_kind[g] >= 4'd2 && dut.c_ev_kind[g] <= 4'd5)
                     || dut.c_ev_kind[g] == 4'd8;
    // G1-Q2: with an event trap in the cycle only the trap's own flag clears.
    assign consumed = dut.n.evf[g] && (dut.n.trap_ev || dut.n.wake);
    always_comb if (norm && latched) begin
      if (dut.ev_live[g]) assert (dut.n.ev_pending[g] || consumed);
      if (dut.q.ev_pending[g] && !(req.valid && req.kind == RK_EVCLR && req.mask[g]))
        assert (dut.n.ev_pending[g] || consumed);
    end
  end endgenerate

  // ---- EV-06: lowest live trap wins; event traps beat MISS / ARB traps ------
  logic [1:0] lo_ei; logic lo_v;
  always_comb begin
    lo_v = 1'b0; lo_ei = '0;
    for (int i = N_EV - 1; i >= 0; i--)
      if (dut.c_ev_trap[i] && dut.ev_live[i] && !(dut.q.enable_rise && dut.c_ev_kind[i] < 4'd6)) begin
        lo_v = 1'b1; lo_ei = 2'(i);
      end
  end
  always_comb if (norm && lo_v)
    assert (dut.n.trap_req && dut.n.trap_ev && dut.n.trap_vec == dut.c_ev_vec[lo_ei]
            && dut.n.evf == 5'(5'd1 << lo_ei));

  // ---- Stretch (Q-08, Q-17, PIN-09) -----------------------------------------
  always_comb if (rst_n) begin
    // never pulls CLK_LP while it is visible high
    if (!dut.q.stretch_pulling && dut.n.stretch_pulling) assert (!dut.vis[clkp]);
    // begins only at a dry point; CPHA = 1 with a pin source: a leading tick
    if (!dut.q.stretching && dut.n.stretching) begin
      assert (norm && tick && dut.c_miss_pol == MP_STRETCH &&
              (!dut.q.active.v || (dut.x_done_trailing && !dut.c_cpha)));   // Q-08 dry points
      if (dut.c_clk_en && dut.c_cpha && dut.c_pin_src) assert (dut.tick_pin_lead);
    end
    // ends when a new entry becomes active, without waiting for a tick
    if (norm && dut.q.stretching && !dut.q.active.v && dut.n.active.v) assert (!dut.n.stretching);
    // ends when the timer stops
    if (norm && dut.q.stretching && dut.t_stop) assert (!dut.n.stretching);
  end

  // ---- ENG-05: CPHA = 0 drives the first bit on activation, not on pending ----
  always_comb if (norm && dut.c_clk_en && !dut.c_cpha && dut.c_drv_dly == 6'd0 &&
                  !dut.q.stretching && dut.c_pinmode[2*dout +: 2] != PM_INPUT &&
                  !dut.q.active.v && a_n_xfer && !untimed_set)
    assert (dut.lpd_n[dout] == ((dut.n.active.job.mode == 2'd1) ? 1'b1 :
            (dut.n.active.job.msb ? dut.n.active.job.sh_out[7] : dut.n.active.job.sh_out[0])));
  // Nothing on DOUT moves without a tick, an activation, a delayed drive or an
  // untimed SET (an XFER entering pending drives nothing).
  always_comb if (norm && !tick && dut.n.active == dut.q.active && !untimed_set &&
                  !dut.q.drv_due.v && !dut.q.stretching && !dut.q.clk_rel.v)   // CLK_LP may equal DOUT without the engine clock
    assert (dut.lpd_n[dout] == dut.lpd_q[dout]);

  // ---- ENG-13: an in-job only ever drives 1 on DOUT ---------------------------
  always_comb if (norm && a_q_xfer && dut.q.active.job.mode == 2'd1 &&
                  a_n_xfer && dut.n.active.job.mode == 2'd1 && !untimed_set &&
                  !(dut.q.drv_due.v && dut.q.drv_ref == 1'b1) &&
                  dut.lpd_n[dout] != dut.lpd_q[dout])
    assert (dut.lpd_n[dout]);

  // ---- ENG-14: after the loss, the job drives 1 on DOUT -----------------------
  always_comb if (norm && a_q_xfer && dut.q.active.job.arb_lost && a_n_xfer &&
                  dut.n.active.job.arb_lost && !untimed_set &&
                  !(dut.q.drv_due.v && dut.q.drv_ref == 1'b1) &&
                  dut.lpd_n[dout] != dut.lpd_q[dout])
    assert (dut.lpd_n[dout]);

  // ---- TMR-11: clock follow holds the timer until CLK_LP is visible high -----
  always_comb if (norm && dut.follow_on && dut.q.follow_wait && !dut.vis[clkp])
    assert (!dut.t_count);

  // ---- covers (VER-03: the cases above are reachable) -----------------------
  always_comb if (rst_n) begin
    cover (norm && tick && a_q_xfer && dut.x_eng_done && dut.q.pending.v);  // back-to-back
    cover (norm && tick && !dut.q.active.v && dut.t_running);               // MISS
    cover (!dut.q.stretching && dut.n.stretching);                           // stretch
    cover (norm && dut.q.stretching && dut.n.active.v && !dut.n.stretching); // stretch end
    cover (norm && dut.q.active.v && dut.q.active.kind == K_WAITQ && !dut.n.active.v); // WAIT.Q done
    cover (a_n_xfer && dut.n.active.job.dflt);                               // DEFAULT job
    cover (dut.n.active.job.arb_lost && a_n_xfer);                           // ARB
    cover (cancel_p);                                                        // cancel
    cover (dut.q.inp.v);                                                     // queue full
  end
endmodule
