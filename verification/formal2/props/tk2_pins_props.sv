// Formal properties of the pin unit (G1-1): PIN-01, PIN-02, PIN-05, PIN-06,
// PIN-08, CON-04 (pin side). Written from requirements 0.2.8 §8 before the
// RTL (failing test first); the RTL author never edits this file.
//
// Reference: requirements text. Where the text leaves a detail open, the ISS
// (sw/tick/iss2.py PinUnit) decides, and the line says so.
import tk2_pkg::*;

module tk2_pins_ftop (
  input logic              clk,
  input logic              rst_n,
  input logic              run,
  input logic [1:0]        enable_r,
  input logic [11:0]       pinmap_t0,
  input logic [11:0]       pinmap_t1,
  input logic [7:0]        pinmode_t0,
  input logic [7:0]        pinmode_t1,
  input logic [tk2_pkg::N_LP-1:0]   gate_mask_t0,
  input logic [tk2_pkg::N_LP-1:0]   gate_mask_t1,
  input logic              gate_open_t0,
  input logic              gate_open_t1,
  input logic [tk2_pkg::N_LP-1:0]   lp_drive_t0,
  input logic [tk2_pkg::N_LP-1:0]   lp_drive_t1,
  input logic [tk2_pkg::N_LP-1:0]   lp_oe_t0,
  input logic [tk2_pkg::N_LP-1:0]   lp_oe_t1,
  input logic [tk2_pkg::N_PHYS-1:0] pad_in
);
  logic [N_PHYS-1:0] pad_out, pad_oe, vis_raw, vis_filt;
  logic [N_LP-1:0]   map_lose_t0, map_lose_t1;

  tk2_pins dut (.*);

  // ---- environment ---------------------------------------------------------
  initial assume (!rst_n);
  logic past_ok = 1'b0;
  always_ff @(posedge clk) past_ok <= 1'b1;
  always_ff @(posedge clk) if (past_ok) assume (rst_n);  // one reset, at the start

  // PinMode 3 is reserved (§9a); open question G1-Q1. Excluded until ruled.
  genvar g;
  generate for (g = 0; g < N_LP; g++) begin : g_mode
    always_comb assume (pinmode_t0[2*g +: 2] != 2'd3 && pinmode_t1[2*g +: 2] != 2'd3);
  end endgenerate

  // ---- reference pad mux (PIN-04/05/06/08) ----------------------------------
  logic [N_PHYS-1:0] r_out, r_oe;
  logic [N_LP-1:0]   r_lose0, r_lose1;
  always_comb begin
    r_out = '0; r_oe = '0; r_lose0 = '0; r_lose1 = '0;
    for (int p = 0; p < N_PHYS; p++) begin
      int n_pp, n_od, n_drv;
      logic any0, have_win, win_bit;
      logic [N_LP-1:0] d0, d1;
      n_pp = 0; n_od = 0; n_drv = 0; any0 = 1'b0; have_win = 1'b0; win_bit = 1'b0;
      d0 = '0; d1 = '0;
      for (int lp = 0; lp < N_LP; lp++) begin
        // thread 0
        if (run && enable_r[0] && pinmode_t0[2*lp +: 2] != PM_INPUT && lp_oe_t0[lp]
            && !(gate_mask_t0[lp] && !gate_open_t0) && pinmap_t0[3*lp +: 3] == 3'(p)) begin
          d0[lp] = 1'b1;
          n_drv++;
          if (pinmode_t0[2*lp +: 2] == PM_PUSHPULL) n_pp++; else n_od++;
          if (!lp_drive_t0[lp]) any0 = 1'b1;
          if (!have_win) begin have_win = 1'b1; win_bit = lp_drive_t0[lp]; end
        end
      end
      for (int lp = 0; lp < N_LP; lp++) begin
        if (run && enable_r[1] && pinmode_t1[2*lp +: 2] != PM_INPUT && lp_oe_t1[lp]
            && !(gate_mask_t1[lp] && !gate_open_t1) && pinmap_t1[3*lp +: 3] == 3'(p)) begin
          d1[lp] = 1'b1;
          n_drv++;
          if (pinmode_t1[2*lp +: 2] == PM_PUSHPULL) n_pp++; else n_od++;
          if (!lp_drive_t1[lp]) any0 = 1'b1;
          if (!have_win) begin have_win = 1'b1; win_bit = lp_drive_t1[lp]; end
        end
      end
      if (n_pp >= 1 && n_drv >= 2) begin
        // PIN-05: the lowest (thread, logical pin) driver wins; all others lose.
        r_out[p] = win_bit; r_oe[p] = 1'b1;
        r_lose0 = r_lose0 | (d0 & ~first_set(d0));
        r_lose1 = r_lose1 | (d0 != '0 ? d1 : (d1 & ~first_set(d1)));
      end else if (n_pp == 1) begin
        r_out[p] = win_bit; r_oe[p] = 1'b1;
      end else if (n_od >= 1) begin
        // PIN-05: open-drain + open-drain is a wired AND, no error.
        r_out[p] = any0 ? 1'b0 : 1'b1;
        r_oe[p]  = any0;
      end
    end
  end

  function automatic logic [N_LP-1:0] first_set(logic [N_LP-1:0] v);
    first_set = v & (~v + 1'b1);
  endfunction

  // ---- PIN-04/05/06/08, CON-04: the pad is the comb. mux of lane registers ----
  always_comb if (rst_n) begin
    assert (pad_oe == r_oe);                       // PIN-05/06/08
    assert ((pad_out & r_oe) == (r_out & r_oe));   // value only where driven
    if (!run) assert (pad_oe == '0);               // PIN-06
  end

  // ---- PIN-05: losers get sticky ERR.MAP, registered (visible next cycle) ----
  logic [N_LP-1:0] lose0_q, lose1_q;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin lose0_q <= '0; lose1_q <= '0; end
    else begin lose0_q <= r_lose0; lose1_q <= r_lose1; end
  always_comb if (rst_n) begin
    assert (map_lose_t0 == lose0_q);
    assert (map_lose_t1 == lose1_q);
  end

  // ---- PIN-01: 2-flop synchroniser, reset 1, never reset by RUN/enable ------
  // PIN-03: a driven pin is sampled as its driven value.
  logic [N_PHYS-1:0] sample, s0, s1, f1, f2;
  assign sample = (pad_oe & pad_out) | (~pad_oe & pad_in);
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin s0 <= '1; s1 <= '1; f1 <= '1; f2 <= '1; end
    else begin s0 <= sample; s1 <= s0; f1 <= s1; f2 <= f1; end
  always_comb if (rst_n) begin
    assert (vis_raw == s1);
    // PIN-02: majority of the last three synchronised values (ISS filt chain).
    assert (vis_filt == ((s1 & f1) | (s1 & f2) | (f1 & f2)));
  end

  // ---- covers ------------------------------------------------------------------
  always_comb if (rst_n) begin
    cover (r_lose0 != '0 && r_lose1 != '0);       // PIN-05 conflict across threads
    cover (r_oe != '0 && run);                     // something driven
    cover (gate_mask_t0 != '0 && !gate_open_t0 && lp_oe_t0 != '0);  // PIN-08 gate closed
  end
endmodule
