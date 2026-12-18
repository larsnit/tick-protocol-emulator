// Tick v2 configuration storage (requirements 0.2.8 §9, §9a).
//
// Shared registers 0x00-0x0F and the two 32-byte thread blocks at 0x10 and
// 0x30 (CFG-01, CFG-07). Each byte stores only its defined bits; reserved
// bytes and bits read 0 and ignore writes (CFG-07), so read-back equals the
// written value on every defined bit (CFG-03). Reset values follow CFG-04:
// threads disabled, RUN 0, pins input, PER = 8.0, everything else 0.
//
// Writes:
// * host byte writes (CFG_WRITE): to the block of an enabled thread they are
//   ignored and set that thread's sticky ERR.CFG (CFG-02); "enabled" is the
//   ENABLE register or the core's registered enable, so a block is never
//   written while its lane can still read it;
// * MTS PER/PHASE/ECFG from the core (CFG-05: the same storage);
// * LINKERR is W1C; set bits of the same cycle win over the clear (HL-05).
// CTRL.SOFT_RESET is self-clearing: the CTRL write itself is the soft_reset
// pulse, so the FIFOs clear at the same edge as the ISS (FIFO-04).
import tk2_pkg::*;

module tk2_cfg (
  input  logic        clk,
  input  logic        rst_n,
  // host byte port (command layer)
  input  logic        h_we,
  input  logic [7:0]  h_addr,
  input  logic [7:0]  h_wdata,
  input  logic [7:0]  h_raddr,
  output logic [7:0]  h_rdata,
  // MTS (core)
  input  logic        m_we,
  input  logic        m_thread,
  input  logic [3:0]  m_spr,
  input  logic [7:0]  m_wdata,
  // status for reads and error sources
  input  logic [1:0]  enable_r,
  input  logic [3:0]  h2t_count_t0,
  input  logic [3:0]  h2t_count_t1,
  input  logic [3:0]  t2h_count_t0,
  input  logic [3:0]  t2h_count_t1,
  input  logic [3:0]  linkerr_set,
  // outputs
  output logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t0,
  output logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t1,
  output logic [1:0]  enable_w,
  output logic        run,
  output logic [5:0]  ctrl,        // stored CTRL bits (RUN in bit 0, SOFT_RESET reads 0)
  output logic [3:0]  linkerr,
  output logic [1:0]  cfg_err_set, // CFG-02, to the core
  output logic        soft_reset
);
  // Storage masks per thread-block offset (§9a; derived from sw/tick/cfg2.py,
  // checked by verification/rtl2/test_g3_units.py).
  localparam logic [7:0] MASK [32] = '{
    8'h77, 8'h77, 8'hFF, 8'h0F, 8'hFF, 8'h07, 8'h0F, 8'h03,
    8'hFF, 8'hFF, 8'hFF, 8'h0F, 8'hFF, 8'hFF, 8'h7F, 8'h7F,
    8'hFF, 8'hFF, 8'hFF, 8'hFF, 8'hFF, 8'hFF, 8'hFF, 8'hFF,
    8'h0F, 8'h0F, 8'h0F, 8'h3F, 8'h3F, 8'hFF, 8'h00, 8'h00
  };
  // CFG-04 reset value: PER = 8.0 (20.4 fixed point 0x00080 -> PER_L = 0x80)
  localparam logic [7:0] PER_L_RESET = 8'h80;

  logic [7:0] blk0 [32] /* verilator public_flat_rw */;
  logic [7:0] blk1 [32] /* verilator public_flat_rw */;
  logic [1:0] en_q /* verilator public_flat_rw */;
  logic [5:0] ctrl_q /* verilator public_flat_rw */;
  logic [3:0] lerr_q /* verilator public_flat_rw */;

  logic       h_thread_wr, h_t;
  logic [4:0] h_off;
  logic [1:0] busy;
  assign busy        = en_q | enable_r;
  assign h_thread_wr = h_we && h_addr >= 8'h10 && h_addr < 8'h50;
  assign h_t         = h_addr >= 8'h30;
  assign h_off       = 5'(h_addr - (h_t ? 8'h30 : 8'h10));

  always_comb begin
    cfg_err_set = 2'b00;
    if (h_thread_wr && busy[h_t] && MASK[h_off] != 8'h00) cfg_err_set[h_t] = 1'b1;
  end

  // MTS write (CFG-05): byte offset and the merged value
  logic [4:0] m_off;
  logic [7:0] m_new;
  logic       m_ecfg;
  always_comb begin
    m_ecfg = 1'b0;
    case (m_spr)
      4'd6:  m_off = 5'(OFF_PER_L);
      4'd7:  m_off = 5'(OFF_PER_M);
      4'd8:  m_off = 5'(OFF_PER_H);
      4'd9:  m_off = 5'(OFF_PHASE_L);
      4'd10: m_off = 5'(OFF_PHASE_H);
      default: begin m_off = 5'(OFF_ENGINE); m_ecfg = 1'b1; end  // ECFG
    endcase
    m_new = m_wdata & MASK[m_off];
  end
  // ECFG: [0] MSB_FIRST -> ENGINE[6], [1] CLK_EN -> ENGINE[7],
  //       [2] CPHA -> CLKCFG[1], [3] CPOL -> CLKCFG[0]; other bits kept.
  logic [7:0] e_eng, e_clk;
  always_comb begin
    e_eng = m_thread ? blk1[OFF_ENGINE] : blk0[OFF_ENGINE];
    e_eng = {m_wdata[1], m_wdata[0], e_eng[5:0]};
    e_clk = ((m_thread ? blk1[OFF_CLKCFG] : blk0[OFF_CLKCFG]) & 8'hFC) | {6'd0, m_wdata[2], m_wdata[3]};
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (int i = 0; i < 32; i++) begin
        blk0[i] <= (i == OFF_PER_L) ? PER_L_RESET : 8'h00;
        blk1[i] <= (i == OFF_PER_L) ? PER_L_RESET : 8'h00;
      end
      en_q <= 2'b00;
      ctrl_q <= '0;
      lerr_q <= '0;
    end else begin
      if (h_we) begin
        case (h_addr)
          8'h00: en_q <= h_wdata[1:0];
          8'h01: ctrl_q <= {h_wdata[5:2], 1'b0, h_wdata[0]};
          default: ;
        endcase
        if (h_thread_wr && !busy[h_t]) begin
          if (h_t) blk1[h_off] <= h_wdata & MASK[h_off];
          else     blk0[h_off] <= h_wdata & MASK[h_off];
        end
      end
      lerr_q <= (lerr_q & ~((h_we && h_addr == 8'h04) ? h_wdata[3:0] : 4'h0)) | linkerr_set;
      if (m_we) begin
        if (m_ecfg) begin
          if (m_thread) begin blk1[OFF_ENGINE] <= e_eng; blk1[OFF_CLKCFG] <= e_clk; end
          else          begin blk0[OFF_ENGINE] <= e_eng; blk0[OFF_CLKCFG] <= e_clk; end
        end else begin
          if (m_thread) blk1[m_off] <= m_new;
          else          blk0[m_off] <= m_new;
        end
      end
    end
  end

  always_comb for (int i = 0; i < 32; i++) begin
    cfg_t0[8*i +: 8] = blk0[i];
    cfg_t1[8*i +: 8] = blk1[i];
  end
  assign enable_w   = en_q;
  assign run        = ctrl_q[0];
  assign ctrl       = ctrl_q;
  assign linkerr    = lerr_q;
  assign soft_reset = h_we && h_addr == 8'h01 && h_wdata[1];

  // Read port (CFG_READ): storage, status, ID; reserved reads 0
  always_comb begin
    h_rdata = 8'h00;
    case (h_raddr)
      8'h00: h_rdata = {6'd0, en_q};
      8'h01: h_rdata = {2'd0, ctrl_q[5:2], 1'b0, ctrl_q[0]};
      8'h02: h_rdata = {4'd0, 4'd8 - h2t_count_t0};
      8'h03: h_rdata = {4'd0, t2h_count_t0};
      8'h04: h_rdata = {4'd0, lerr_q};
      8'h05: h_rdata = ID_V2;
      8'h06: h_rdata = {4'd0, 4'd8 - h2t_count_t1};
      8'h07: h_rdata = {4'd0, t2h_count_t1};
      default: begin
        if (h_raddr >= 8'h10 && h_raddr < 8'h30) h_rdata = blk0[5'(h_raddr - 8'h10)];
        else if (h_raddr >= 8'h30 && h_raddr < 8'h50) h_rdata = blk1[5'(h_raddr - 8'h30)];
      end
    endcase
  end

endmodule
