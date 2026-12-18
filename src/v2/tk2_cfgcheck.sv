// Enable-time configuration check (CFG-06): cfg_ok = 0 rejects the enable and
// sets sticky ERR.CFG in the core. Same rules as cfg2.enable_ok (0.2.8):
// ENG-09 distinct DOUT/DIN/CLK_LP with the engine clock; event kinds 9..15
// reserved; no trap on a level kind (EV-06); the PIN-08 gate event is a
// level kind; ENG-11/12 delays at most the minimum tick spacing, floor(PER)
// or floor(2*PER) with the engine clock (timer source only).
import tk2_pkg::*;

module tk2_cfgcheck (
  input  logic [8*tk2_pkg::CFG_BYTES-1:0] cfg,
  output logic                            ok
);
  logic [7:0]  eng, clkcfg, tickc, oeg;
  logic [19:0] per;
  logic [20:0] scaled;
  logic [16:0] spacing;
  logic [1:0]  dout, din, clk_lp;
  logic [3:0]  gk;
  assign scaled  = cfg[8*OFF_ENGINE + 7] ? {per, 1'b0} : {1'b0, per};
  assign spacing = (scaled[20:4] == 17'd0) ? 17'd1 : scaled[20:4];
  assign gk      = cfg[8*OFF_EV0_CFG + 16*cfg[8*OFF_OE_GATE + 4 +: 2] +: 4];
  always_comb begin
    eng    = cfg[8*OFF_ENGINE +: 8];
    tickc  = cfg[8*OFF_TICK +: 8];
    oeg    = cfg[8*OFF_OE_GATE +: 8];
    clkcfg = cfg[8*OFF_CLKCFG +: 8];
    per    = {cfg[8*OFF_PER_H +: 4], cfg[8*OFF_PER_M +: 8], cfg[8*OFF_PER_L +: 8]};
    dout   = eng[1:0]; din = eng[3:2]; clk_lp = eng[5:4];
    ok = 1'b1;
    if (eng[7] && (dout == din || dout == clk_lp || din == clk_lp)) ok = 1'b0;   // ENG-09
    for (int i = 0; i < N_EV; i++) begin
      logic [3:0] k;
      k = cfg[8*(OFF_EV0_CFG + 2*i) +: 4];
      if (k > 4'd8) ok = 1'b0;                                                   // §9a
      if (cfg[8*(OFF_EV0_TRAP + 2*i)] && (k == 4'd0 || k == 4'd1)) ok = 1'b0;    // EV-06
    end
    if (oeg[3:0] != 4'd0 && gk != 4'd0 && gk != 4'd1) ok = 1'b0;               // PIN-08
    if (!tickc[0] && ({13'd0, cfg[8*OFF_SMP_DLY +: 4]} > spacing ||
                      {11'd0, cfg[8*OFF_DRV_DLY +: 6]} > spacing)) ok = 1'b0;    // ENG-11/12
  end
  logic unused;
  assign unused = ^{clkcfg, tickc[7:1], oeg[7:4], eng[6], scaled[3:0]};
endmodule
