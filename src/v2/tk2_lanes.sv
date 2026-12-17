// Tick v2 gate-1 top: two lanes + pin unit (requirements 0.2.8 §7, §8).
//
// G1-0 STUB. Every output sits at its reset value (SYS-05) and only the
// VER-04 debug cycle counter runs. The shadow harness must fail on this stub
// at the first cycle a lane output or pad differs from the ISS; that proves
// the harness can fail (G1-0 exit check). G1-1 replaces the body.
import tk2_pkg::*;

module tk2_lanes (
  input  logic                  clk,
  input  logic                  rst_n,
  // per thread (t0 / t1): 32-byte config thread block, request, control
  input  logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t0,
  input  logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t1,
  input  tk2_pkg::lane_req_t             req_t0,
  input  tk2_pkg::lane_req_t             req_t1,
  input  logic [1:0]            enable_w,
  input  logic [1:0]            enable_r,
  input  logic [1:0]            sig,
  input  logic [1:0]            h2t_empty,
  input  logic [1:0]            t2h_full,
  input  logic                  run,
  input  logic [tk2_pkg::N_PHYS-1:0]     pad_in,
  // outputs
  output tk2_pkg::lane_out_t             lane_t0,
  output tk2_pkg::lane_out_t             lane_t1,
  output logic [tk2_pkg::N_LP-1:0]       map_lose_t0,
  output logic [tk2_pkg::N_LP-1:0]       map_lose_t1,
  output logic [1:0]            cfg_ok,
  output logic [tk2_pkg::N_PHYS-1:0]     pad_out,
  output logic [tk2_pkg::N_PHYS-1:0]     pad_oe,
  output logic [tk2_pkg::N_PHYS-1:0]     vis_raw,
  output logic [tk2_pkg::N_PHYS-1:0]     vis_filt,
  output logic [15:0]           dbg_cycle
);

  // VER-04 debug marker: cycles since reset release.
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) dbg_cycle <= '0;
    else        dbg_cycle <= dbg_cycle + 16'd1;
  end

  tk2_pkg::lane_out_t rst_out;
  always_comb begin
    rst_out        = '0;
    rst_out.credit = 2'(QUEUE_CAP);
  end

  assign lane_t0     = rst_out;
  assign lane_t1     = rst_out;
  assign map_lose_t0 = '0;
  assign map_lose_t1 = '0;
  assign cfg_ok      = '1;  // stub: every config accepted
  assign pad_out     = '0;
  assign pad_oe      = '0;
  assign vis_raw     = '1;
  assign vis_filt    = '1;

  // Inputs unused by the stub.
  logic unused;
  assign unused = ^{cfg_t0, cfg_t1, req_t0, req_t1, enable_w, enable_r, sig,
                    h2t_empty, t2h_full, run, pad_in};

endmodule
