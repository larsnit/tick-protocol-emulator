// Tick v2 lane timer (TMR-01..06, 08, 11; CON-10, CON-12).
//
// G1-0 STUB: interface only. Outputs at reset values; the G1-1 properties in
// verification/formal2/props/tk2_timer_props.sv fail on it by design.
//
// Cycle convention (ISS lane2.Timer): `start` / `stop` / `resync` are this
// cycle's timer command; `tick_r` is the registered tick consumed by the
// queue in the cycle it is high (TMR-05: decided from state at the end of
// the previous cycle). `time_v` is TIME at the start of the cycle (TMR-08).
import tk2_pkg::*;

module tk2_timer (
  input  logic              clk,
  input  logic              rst_n,
  input  logic              clear,      // lane reset (enable rise / disable / cancel)
  input  logic [tk2_pkg::PER_W-1:0]  per_fp,     // 20.4 fixed point (TMR-01)
  input  logic [15:0]       phase,
  input  logic              start,      // CON-12 start / CON-10 re-arm
  input  logic              stop,       // TMR-03
  input  logic              count_en,   // 0: pin-edge source, or TMR-11 hold
  input  logic              resync,     // TMR-11: next interval from the visible rise
  output logic              running,
  output logic [tk2_pkg::TIME_W-1:0] time_v,
  output logic              tick_r
);
  assign running = 1'b0;
  assign time_v  = '0;
  assign tick_r  = 1'b0;

  logic unused;
  assign unused = ^{clk, rst_n, clear, per_fp, phase, start, stop, count_en, resync};
endmodule
