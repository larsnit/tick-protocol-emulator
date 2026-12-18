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
  logic [PER_W:0]  per_eff, sum;

  always_comb begin
    per_eff      = (per_fp < PER_W'(PER_MIN)) ? (PER_W+1)'(PER_MIN) : {1'b0, per_fp};
    running_n    = running;
    accum_n      = accum;
    phase_left_n = phase_left;
    time_n       = time_v;
    tick_n       = 1'b0;
    sum          = '0;
    if (stop) begin
      running_n    = 1'b0;
      accum_n      = '0;
      phase_left_n = '0;
    end else begin
      if (start) begin
        running_n    = 1'b1;
        accum_n      = '0;
        phase_left_n = phase;
        time_n       = '0;
      end else if (resync && running) begin
        accum_n      = '0;          // TMR-11
        phase_left_n = '0;
      end
      if (running_n) begin
        time_n = time_n + 1'b1;      // TMR-08, wraps
        if (count_en) begin
          if (phase_left_n != 16'd0) begin
            phase_left_n = phase_left_n - 1'b1;
            tick_n       = (phase_left_n == 16'd0);
          end else begin
            sum = accum_n + (PER_W+1)'(ACCUM_STEP);
            if (sum >= per_eff) begin
              accum_n = sum - per_eff;
              tick_n  = 1'b1;
            end else begin
              accum_n = sum;
            end
          end
        end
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
