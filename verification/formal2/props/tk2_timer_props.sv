// Formal properties of the lane timer (G1-1): TMR-01, TMR-02, TMR-03,
// TMR-08, CON-12. Written from requirements 0.2.8 §7.2 and §3 before the RTL.
//
// Ghost model: from a start in cycle a (PER and PHASE constant while running,
// no further start/stop/resync), tick n (n = 0, 1, ...) is consumed in the
// cycle c whose elapsed time e = c - a satisfies, in 1/16-cycle units,
//     0 <= 16*e - target(n) < 16,
//     target(n) = 16*PHASE + n*PER_eff   (PHASE >= 1)
//               = (n+1)*PER_eff          (PHASE = 0)      (CON-12, TMR-02)
// and no tick falls between two such cycles. PER_eff = max(PER, 1.0) (TMR-01).
// Widths are reduced by assumption (PER < 6.0, PHASE < 8) to keep BMC small;
// the RTL is not parameterised for this.
import tk2_pkg::*;

module tk2_timer_ftop (
  input logic             clk,
  input logic             rst_n,
  input logic             clear,
  input logic             hold,
  input logic [tk2_pkg::PER_W-1:0] per_fp,
  input logic [15:0]      phase,
  input logic             start,
  input logic             stop,
  input logic             count_en,
  input logic             resync
);
  logic              running, running_nxt, tick_r;
  logic [TIME_W-1:0] time_v;

  tk2_timer dut (.*);

  // ---- environment ---------------------------------------------------------
  initial assume (!rst_n);
  logic past_ok = 1'b0;
  always_ff @(posedge clk) past_ok <= 1'b1;
  always_ff @(posedge clk) if (past_ok) assume (rst_n);

  always_comb assume (!(start && stop));   // TMR-04 holds at the lane (asserted there)
  always_comb assume (per_fp < 20'd96 && phase < 16'd8);
  // The scenario: timer source, no resync, no clear; PER/PHASE change only
  // while the timer is stopped.
  always_comb assume (count_en && !resync && !clear && !hold);
  always_ff @(posedge clk) if (past_ok && running) begin
    assume (per_fp == $past(per_fp));
    assume (phase == $past(phase));
  end

  // ---- ghost --------------------------------------------------------------------
  // target(n) kept incrementally (no multiplier): set at start, + PER_eff per tick.
  logic        g_on;
  logic [15:0] g_e;
  logic [15:0] g_n;
  logic [23:0] g_target, g_per;
  wire  [19:0] per_eff   = (per_fp < 20'(PER_MIN)) ? 20'(PER_MIN) : per_fp;
  wire  [23:0] target    = g_target;
  wire  [23:0] sixteen_e = {g_e[15:0], 4'b0} & 24'hFFFFFF;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      g_on <= 1'b0; g_e <= '0; g_n <= '0; g_target <= '0; g_per <= '0;
    end else if (stop) begin
      g_on <= 1'b0;
    end else if (start) begin
      g_on <= 1'b1; g_e <= 16'd1; g_n <= '0; g_per <= 24'(per_eff);
      g_target <= (phase != 16'd0) ? {4'b0, phase, 4'b0} : 24'(per_eff);
    end else if (g_on) begin
      g_e <= g_e + 16'd1;
      if (tick_r) begin g_n <= g_n + 16'd1; g_target <= g_target + g_per; end
    end
  end

  always_comb if (rst_n && g_on) begin
    // TMR-02 / CON-12: never late, never early.
    assert (sixteen_e < target + 24'd16);               // tick n has not been skipped
    if (tick_r) assert (sixteen_e >= target);           // tick n not before its time
    assert (running);                                   // TMR-03: only stop stops it
    assert (time_v == g_e);                             // TMR-08: TIME = k in cycle s+k
  end
  always_comb if (rst_n && !g_on) begin
    assert (!running && !tick_r);                       // TMR-03: stopped, and no tick
  end

  // ---- covers -------------------------------------------------------------------
  always_comb if (rst_n) begin
    cover (g_on && tick_r && g_n == 16'd3 && g_per[3:0] != 4'd0);  // fractional PER, 4th tick
    cover (g_on && tick_r && g_n == 16'd1);
  end
endmodule
