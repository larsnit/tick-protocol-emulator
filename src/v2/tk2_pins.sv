// Tick v2 pin unit (PIN-01..09, CON-04/05/06).
//
// lp_drive / lp_oe are the lanes' registered drive state (the action-cycle
// register, L_OUT = 1); pad_out / pad_oe are the combinational pad mux of
// those registers (ISS-07: no second register). vis_raw is the 2-flop
// synchroniser output (PIN-01, reset 1, never reset by RUN or enables);
// vis_filt is the 3-sample majority over the synchronised value (PIN-02).
// map_lose is registered (PIN-05, read by the core one cycle later).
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
  // Drivers in (thread, logical pin) order: index i = 4*t + lp (PIN-05 rank).
  logic [7:0]       drv_en, drv_bit, drv_pp, drv_od;
  logic [7:0][2:0]  drv_phys;

  always_comb begin
    for (int lp = 0; lp < N_LP; lp++) begin
      drv_en[lp]     = run && enable_r[0] && pinmode_t0[2*lp +: 2] != PM_INPUT && lp_oe_t0[lp]
                       && !(gate_mask_t0[lp] && !gate_open_t0);
      drv_en[4+lp]   = run && enable_r[1] && pinmode_t1[2*lp +: 2] != PM_INPUT && lp_oe_t1[lp]
                       && !(gate_mask_t1[lp] && !gate_open_t1);
      drv_bit[lp]    = lp_drive_t0[lp];
      drv_bit[4+lp]  = lp_drive_t1[lp];
      drv_pp[lp]     = pinmode_t0[2*lp +: 2] == PM_PUSHPULL;
      drv_pp[4+lp]   = pinmode_t1[2*lp +: 2] == PM_PUSHPULL;
      drv_od[lp]     = pinmode_t0[2*lp +: 2] == PM_OPENDRAIN;
      drv_od[4+lp]   = pinmode_t1[2*lp +: 2] == PM_OPENDRAIN;
      drv_phys[lp]   = pinmap_t0[3*lp +: 3];
      drv_phys[4+lp] = pinmap_t1[3*lp +: 3];
    end
  end

  logic [7:0] lose;
  always_comb begin
    pad_out = '0;
    pad_oe  = '0;
    lose    = '0;
    for (int p = 0; p < N_PHYS; p++) begin
      logic [7:0] on;
      logic       have_pp, many, any0, first_bit;
      logic [7:0] first;
      for (int i = 0; i < 8; i++) on[i] = drv_en[i] && drv_phys[i] == 3'(p);
      have_pp   = |(on & drv_pp);
      // "two or more" counts push-pull and open-drain drivers (ISS PinUnit).
      many      = ((on & (drv_pp | drv_od)) & ((on & (drv_pp | drv_od)) - 8'd1)) != 8'd0;
      any0      = |(on & drv_od & ~drv_bit);
      first     = on & (~on + 8'd1);                  // lowest-ranked driver
      first_bit = |(first & drv_bit);
      if (have_pp && many) begin
        pad_out[p] = first_bit;                       // PIN-05: lowest (t, lp) wins
        pad_oe[p]  = 1'b1;
        lose       = lose | (on & ~first);
      end else if (have_pp) begin
        pad_out[p] = |(on & drv_pp & drv_bit);        // the one push-pull driver
        pad_oe[p]  = 1'b1;
      end else if (|(on & drv_od)) begin
        pad_out[p] = !any0;                           // wired AND, no error
        pad_oe[p]  = any0;
      end else if (on != 8'd0) begin
        pad_out[p] = first_bit;                       // reserved mode 3 (G1-Q1)
        pad_oe[p]  = 1'b1;
      end
    end
  end

  // PIN-01 / PIN-03: the first stage samples the pad level, which is the
  // driven value where OE is on. PIN-02: majority of the last three values.
  logic [N_PHYS-1:0] s0, f1, f2, sample;
  assign sample = (pad_oe & pad_out) | (~pad_oe & pad_in);
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      s0 <= '1; vis_raw <= '1; f1 <= '1; f2 <= '1;
      map_lose_t0 <= '0; map_lose_t1 <= '0;
    end else begin
      s0 <= sample; vis_raw <= s0; f1 <= vis_raw; f2 <= f1;
      map_lose_t0 <= lose[3:0];
      map_lose_t1 <= lose[7:4];
    end
  end
  assign vis_filt = (vis_raw & f1) | (vis_raw & f2) | (f1 & f2);
endmodule
