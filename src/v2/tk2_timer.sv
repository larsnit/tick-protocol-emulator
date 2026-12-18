// Tick v2 lane timer (TMR-01..06, 08, 11; CON-10, CON-12).
//
// Cycle convention (ISS lane2.Timer): `start` / `stop` / `resync` are this
// cycle's timer command; `tick_r` is the registered tick consumed by the
// queue in the cycle it is high (TMR-05: decided from state at the end of
// the previous cycle, no path from the adder into queue logic). `time_v` is
// TIME during the cycle (TMR-08: k in cycle s+k after a start in s).
// `running_nxt` is the running state after this cycle's command, which the
// lane needs in the same cycle for the stretch end (Q-17).
import tk2_pkg::*;

module tk2_timer (
  input  logic              clk,
  input  logic              rst_n,
  input  logic              clear,      // lane reset on enable rise: everything to 0
  input  logic              hold,       // lane frozen (RUN = 0): state held
  input  logic [tk2_pkg::PER_W-1:0]  per_fp,     // 20.4 fixed point (TMR-01)
  input  logic [15:0]       phase,
  input  logic              start,      // CON-12 start / CON-10 re-arm
  input  logic              stop,       // TMR-03 (also the lane's queue clear)
  input  logic              count_en,   // 0: pin-edge source, or TMR-11 hold
  input  logic              resync,     // TMR-11: next interval from the visible rise
  output logic              running,
  output logic              running_nxt,
  output logic [tk2_pkg::TIME_W-1:0] time_v,
  output logic              tick_r
);
  logic [PER_W:0]  accum, accum_n;   // one bit wider: accum + 16 before the compare
  logic [15:0]     phase_left, phase_left_n;
  logic [TIME_W-1:0] time_n;
  logic            running_n, tick_n;
  logic [PER_W:0]  per_eff;

  // One counting step from (acc, ph): the phase countdown first, then the
  // accumulator. Evaluated for the three possible starting points below so
  // that the adder and the compare depend only on registers and
  // configuration; the late lane commands (start, stop, resync, count_en)
  // only select among the results (PERF-01: they arrive at the end of a long
  // lane path).
  typedef struct packed {
    logic [PER_W:0] acc;
    logic [15:0]    ph;
    logic           tick;
  } step_t;

  function automatic step_t count_step(logic [PER_W:0] acc, logic [15:0] ph,
                                       logic [PER_W:0] pe);
    step_t r;
    logic [PER_W:0] sm;
    r.acc = acc; r.ph = ph; r.tick = 1'b0;
    if (ph != 16'd0) begin
      r.ph   = ph - 1'b1;
      r.tick = (r.ph == 16'd0);
    end else begin
      sm = acc + (PER_W+1)'(ACCUM_STEP);
      if (sm >= pe) begin r.acc = sm - pe; r.tick = 1'b1; end
      else                 r.acc = sm;
    end
    count_step = r;
  endfunction

  step_t s_keep, s_start, s_resync;

  always_comb begin
    per_eff  = (per_fp < PER_W'(PER_MIN)) ? (PER_W+1)'(PER_MIN) : {1'b0, per_fp};
    s_keep   = count_step(accum, phase_left, per_eff);   // running, no command
    s_start  = count_step('0, phase, per_eff);           // start: phase loaded, accum 0
    s_resync = count_step('0, 16'd0, per_eff);           // TMR-11 resync

    running_n    = running;
    accum_n      = accum;
    phase_left_n = phase_left;
    time_n       = time_v;
    tick_n       = 1'b0;
    if (stop) begin
      running_n    = 1'b0;
      accum_n      = '0;
      phase_left_n = '0;
    end else if (start) begin
      running_n = 1'b1;
      time_n    = TIME_W'(1);                              // TMR-08: 0, then +1
      if (count_en) begin
        accum_n = s_start.acc; phase_left_n = s_start.ph; tick_n = s_start.tick;
      end else begin
        accum_n = '0;          phase_left_n = phase;
      end
    end else if (running) begin
      time_n = time_v + 1'b1;                              // TMR-08, wraps
      if (resync) begin
        if (count_en) begin
          accum_n = s_resync.acc; phase_left_n = s_resync.ph; tick_n = s_resync.tick;
        end else begin
          accum_n = '0;           phase_left_n = '0;
        end
      end else if (count_en) begin
        accum_n = s_keep.acc; phase_left_n = s_keep.ph; tick_n = s_keep.tick;
      end
    end
    running_nxt = hold ? running : running_n;
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      running <= 1'b0; accum <= '0; phase_left <= '0; time_v <= '0; tick_r <= 1'b0;
    end else if (clear) begin
      running <= 1'b0; accum <= '0; phase_left <= '0; time_v <= '0; tick_r <= 1'b0;
    end else if (!hold) begin
      running <= running_n; accum <= accum_n; phase_left <= phase_left_n;
      time_v <= time_n; tick_r <= tick_n;
    end
  end
endmodule
