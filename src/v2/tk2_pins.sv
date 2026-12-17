// Tick v2 pin unit (PIN-01..09, CON-04/05/06).
//
// G1-0 STUB: interface only. The G1-1 properties in
// verification/formal2/props/tk2_pins_props.sv fail on it by design.
//
// lp_drive / lp_oe are the lanes' registered drive state (the action-cycle
// register, L_OUT = 1); pad_out / pad_oe are the combinational pad mux of
// those registers (ISS-07: no second register). vis_raw is the 2-flop
// synchroniser output (PIN-01, reset 1); vis_filt the 3-sample majority over
// the synchronised value (PIN-02). map_lose is registered (PIN-05).
import tk2_pkg::*;

module tk2_pins (
  input  logic              clk,
  input  logic              rst_n,
  input  logic              run,
  input  logic [1:0]        enable_r,
  input  logic [11:0]       pinmap_t0,   // 4 x 3-bit physical pin
  input  logic [11:0]       pinmap_t1,
  input  logic [7:0]        pinmode_t0,  // 4 x 2-bit PinMode
  input  logic [7:0]        pinmode_t1,
  input  logic [tk2_pkg::N_LP-1:0]   gate_mask_t0, // PIN-08 OE-gate LP mask
  input  logic [tk2_pkg::N_LP-1:0]   gate_mask_t1,
  input  logic              gate_open_t0,
  input  logic              gate_open_t1,
  input  logic [tk2_pkg::N_LP-1:0]   lp_drive_t0,
  input  logic [tk2_pkg::N_LP-1:0]   lp_drive_t1,
  input  logic [tk2_pkg::N_LP-1:0]   lp_oe_t0,
  input  logic [tk2_pkg::N_LP-1:0]   lp_oe_t1,
  input  logic [tk2_pkg::N_PHYS-1:0] pad_in,
  output logic [tk2_pkg::N_PHYS-1:0] pad_out,
  output logic [tk2_pkg::N_PHYS-1:0] pad_oe,
  output logic [tk2_pkg::N_PHYS-1:0] vis_raw,
  output logic [tk2_pkg::N_PHYS-1:0] vis_filt,
  output logic [tk2_pkg::N_LP-1:0]   map_lose_t0,
  output logic [tk2_pkg::N_LP-1:0]   map_lose_t1
);
  assign pad_out     = '0;
  assign pad_oe      = '0;
  assign vis_raw     = '1;
  assign vis_filt    = '1;
  assign map_lose_t0 = '0;
  assign map_lose_t1 = '0;

  logic unused;
  assign unused = ^{clk, rst_n, run, enable_r, pinmap_t0, pinmap_t1, pinmode_t0, pinmode_t1,
                    gate_mask_t0, gate_mask_t1, gate_open_t0, gate_open_t1, lp_drive_t0,
                    lp_drive_t1, lp_oe_t0, lp_oe_t1, pad_in};
endmodule
