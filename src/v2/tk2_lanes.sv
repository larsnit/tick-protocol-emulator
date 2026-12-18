// Tick v2 gate-1 top: two lanes + pin unit (requirements 0.2.8 §7, §8).
//
// Inputs that later gates drive from registers (config bytes, core requests,
// enables, FIFO status) are plain ports here; the shadow harness drives them
// from the ISS. dbg_cycle is the VER-04 debug marker.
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

  logic [3:0] lp_drive_t0, lp_drive_t1, lp_oe_t0, lp_oe_t1;
  logic       gate_open_t0, gate_open_t1;

  tk2_cfgcheck u_chk0 (.cfg(cfg_t0), .ok(cfg_ok[0]));
  tk2_cfgcheck u_chk1 (.cfg(cfg_t1), .ok(cfg_ok[1]));

  tk2_lane u_lane0 (
    .clk, .rst_n, .cfg(cfg_t0), .cfg_ok(cfg_ok[0]), .req(req_t0),
    .en_w(enable_w[0]), .en_r(enable_r[0]), .run, .sig(sig[0]),
    .h2t_empty(h2t_empty[0]), .t2h_full(t2h_full[0]), .vis_raw, .vis_filt,
    .lout(lane_t0), .lp_drive(lp_drive_t0), .lp_oe(lp_oe_t0), .gate_open(gate_open_t0)
  );
  tk2_lane u_lane1 (
    .clk, .rst_n, .cfg(cfg_t1), .cfg_ok(cfg_ok[1]), .req(req_t1),
    .en_w(enable_w[1]), .en_r(enable_r[1]), .run, .sig(sig[1]),
    .h2t_empty(h2t_empty[1]), .t2h_full(t2h_full[1]), .vis_raw, .vis_filt,
    .lout(lane_t1), .lp_drive(lp_drive_t1), .lp_oe(lp_oe_t1), .gate_open(gate_open_t1)
  );

  tk2_pins u_pins (
    .clk, .rst_n, .run, .enable_r,
    .pinmap_t0({cfg_t0[8*OFF_PINMAP_HI+4 +: 3], cfg_t0[8*OFF_PINMAP_HI +: 3],
                cfg_t0[8*OFF_PINMAP_LO+4 +: 3], cfg_t0[8*OFF_PINMAP_LO +: 3]}),
    .pinmap_t1({cfg_t1[8*OFF_PINMAP_HI+4 +: 3], cfg_t1[8*OFF_PINMAP_HI +: 3],
                cfg_t1[8*OFF_PINMAP_LO+4 +: 3], cfg_t1[8*OFF_PINMAP_LO +: 3]}),
    .pinmode_t0(cfg_t0[8*OFF_PINMODE +: 8]), .pinmode_t1(cfg_t1[8*OFF_PINMODE +: 8]),
    .gate_mask_t0(cfg_t0[8*OFF_OE_GATE +: 4]), .gate_mask_t1(cfg_t1[8*OFF_OE_GATE +: 4]),
    .gate_open_t0, .gate_open_t1, .lp_drive_t0, .lp_drive_t1, .lp_oe_t0, .lp_oe_t1,
    .pad_in, .pad_out, .pad_oe, .vis_raw, .vis_filt, .map_lose_t0, .map_lose_t1
  );

endmodule
