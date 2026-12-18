// Formal properties of the SoC layer below the host link (gate 3): tk2_soc
// with the real configuration storage (tk2_cfg) and the four real FIFOs, and
// a free cluster (tk2_cluster_free.sv: every output, including the core's FIFO
// strobes, configuration writes and enable_r, free in every cycle). Every
// host-operation input is free as well.
//   HL-05    a push to thread t changes only FIFO t; a dropped push sets OVERFLOW
//   HL-05/v1 LINKERR bits are sticky until written 1 (W1C)
//   FIFO-03  registered status consistent with the occupancy (count <= 8)
//   FIFO-04  soft reset clears all four FIFOs
//   IMEM-02/03, D3  host IMEM/DMEM operations while a thread is enabled never
//            reach the memories and set LINKERR.IMEM_REJECTED
//   CFG-02   a host write to an enabled thread's block changes nothing there
//            and raises that thread's ERR.CFG
import tk2_pkg::*;

module tk2_soc_ftop (
  input logic                       clk,
  input logic                       rst_n,
  input logic [tk2_pkg::N_PHYS-1:0] pad_in,
  input logic [1:0]  hop_push,
  input logic [7:0]  hop_push_byte_t0,
  input logic [7:0]  hop_push_byte_t1,
  input logic [1:0]  hop_push_last,
  input logic [1:0]  hop_push_cmd,
  input logic [1:0]  hop_pull,
  input logic        hop_cfg_we,
  input logic [7:0]  hop_cfg_addr,
  input logic [7:0]  hop_cfg_wdata,
  input logic [7:0]  hop_cfg_raddr,
  input logic        hop_imem_we,
  input logic        hop_imem_re,
  input logic [6:0]  hop_imem_addr,
  input logic [15:0] hop_imem_wdata,
  input logic        hop_dmem_we,
  input logic        hop_dmem_re,
  input logic [5:0]  hop_dmem_addr,
  input logic [7:0]  hop_dmem_wdata,
  input logic [3:0]  hop_linkerr_set,
  // free cluster outputs (tk2_cluster_free.sv)
  input logic [15:0] fr_imem_rdata,
  input logic [7:0] fr_dmem_rdata,
  input logic [1:0] fr_fifo_pop,
  input logic [1:0] fr_fifo_push,
  input logic [1:0] fr_push_tag,
  input logic [7:0] fr_push_data,
  input logic fr_cfg_we,
  input logic fr_cfg_thread,
  input logic [3:0] fr_cfg_spr,
  input logic [7:0] fr_cfg_wdata,
  input logic fr_dmem_we,
  input logic [5:0] fr_dmem_addr,
  input logic [7:0] fr_dmem_wdata,
  input tk2_pkg::thread_st_t fr_st_t0,
  input tk2_pkg::thread_st_t fr_st_t1,
  input logic fr_parity,
  input logic fr_x_valid,
  input logic [1:0] fr_enable_r,
  input tk2_pkg::lane_req_t fr_req_t0,
  input tk2_pkg::lane_req_t fr_req_t1,
  input logic [1:0] fr_sig,
  input tk2_pkg::lane_out_t fr_lane_t0,
  input tk2_pkg::lane_out_t fr_lane_t1,
  input logic [tk2_pkg::N_LP-1:0] fr_map_lose_t0,
  input logic [tk2_pkg::N_LP-1:0] fr_map_lose_t1,
  input logic [1:0] fr_cfg_ok,
  input logic [tk2_pkg::N_PHYS-1:0] fr_pad_out,
  input logic [tk2_pkg::N_PHYS-1:0] fr_pad_oe,
  input logic [tk2_pkg::N_PHYS-1:0] fr_vis_raw,
  input logic [tk2_pkg::N_PHYS-1:0] fr_vis_filt,
  input logic [15:0] fr_dbg_cycle
);
  logic [3:0] linkerr, h2t_count_t0, h2t_count_t1, t2h_count_t0, t2h_count_t1;
  logic [79:0] f_h2t_mem_t0, f_h2t_mem_t1, f_t2h_mem_t0, f_t2h_mem_t1;
  logic [1:0] enable_w, enable_r, fifo_pop, fifo_push;
  logic [5:0] ctrl;
  logic       cfg_we, cfg_thread;
  logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t0, cfg_t1;

  /* verilator lint_off PINCONNECTEMPTY */
  tk2_soc dut (
    .clk, .rst_n, .pad_in, .pad_out(), .pad_oe(),
    .hop_push, .hop_push_byte_t0, .hop_push_byte_t1, .hop_push_last, .hop_push_cmd, .hop_pull,
    .hop_cfg_we, .hop_cfg_addr, .hop_cfg_wdata, .hop_cfg_raddr, .cfg_rdata(),
    .hop_imem_we, .hop_imem_re, .hop_imem_addr, .hop_imem_wdata, .imem_rdata(),
    .hop_dmem_we, .hop_dmem_re, .hop_dmem_addr, .hop_dmem_wdata, .dmem_rdata(),
    .hop_linkerr_set, .t2h_head_t0(), .t2h_head_t1(), .t2h_empty(), .h2t_full(),
    .st_run(), .st_err(), .st_irq(), .st_linkerr(), .st_miss(), .st_tick(),
    .st_t0(), .st_t1(), .parity(), .enable_r, .req_t0(), .req_t1(), .sig(),
    .lane_t0(), .lane_t1(), .map_lose_t0(), .map_lose_t1(), .cfg_ok(), .vis_raw(),
    .vis_filt(), .dbg_cycle(), .cfg_t0, .cfg_t1, .enable_w, .ctrl, .linkerr,
    .f_h2t_mem_t0, .f_h2t_mem_t1, .f_t2h_mem_t0, .f_t2h_mem_t1,
    .f_h2t_rd_t0(), .f_h2t_rd_t1(), .f_t2h_rd_t0(), .f_t2h_rd_t1(),
    .h2t_count_t0, .h2t_count_t1, .t2h_count_t0, .t2h_count_t1,
    .fifo_pop, .fifo_push, .push_tag(), .push_data(), .cfg_we, .cfg_thread,
    .cfg_spr(), .cfg_wdata(), .dmem_we(), .dmem_addr(), .dmem_wdata(), .x_valid()
  );
  /* verilator lint_on PINCONNECTEMPTY */

  // one reset, in the first cycle
  logic past_ok = 1'b0;
  always_ff @(posedge clk) past_ok <= 1'b1;
  always_comb assume (rst_n == past_ok);

  logic busy, srst;
  assign busy = |(enable_w | enable_r);
  assign srst = hop_cfg_we && hop_cfg_addr == 8'h01 && hop_cfg_wdata[1];

  // host write to a thread block (offsets 0x00-0x1D), thread and offset
  logic       hw_blk, hw_t;
  logic [4:0] hw_off;
  assign hw_blk = hop_cfg_we && hop_cfg_addr >= 8'h10 && hop_cfg_addr < 8'h50 &&
                  5'(hop_cfg_addr[4:0] - 5'h10) < 5'h1E;
  assign hw_t   = hop_cfg_addr >= 8'h30;
  assign hw_off = hop_cfg_addr[4:0] - 5'h10;   // 0x10 -> 0, 0x30 -> 0

  logic blk_busy, err_t;
  assign blk_busy = hw_t ? (enable_w[1] || enable_r[1]) : (enable_w[0] || enable_r[0]);
  assign err_t    = hw_t ? dut.cfg_err_set[1] : dut.cfg_err_set[0];

  // previous-cycle copies
  logic        p_ok, p_srst, p_busy, p_rej, p_cfg_rej, p_cfg_t, p_drop;
  logic [1:0]  p_push, p_mwe;
  logic [3:0]  p_lerr, p_w1c;
  logic [3:0]  p_cnt [4];
  logic [79:0] p_mem [4];
  logic [4:0]  p_off;
  logic [7:0]  p_blk_byte;

  logic [3:0]  cnt [4];
  logic [79:0] mem [4];
  assign cnt[0] = h2t_count_t0; assign cnt[1] = h2t_count_t1;
  assign cnt[2] = t2h_count_t0; assign cnt[3] = t2h_count_t1;
  assign mem[0] = f_h2t_mem_t0; assign mem[1] = f_h2t_mem_t1;
  assign mem[2] = f_t2h_mem_t0; assign mem[3] = f_t2h_mem_t1;

  logic [7:0] blk_byte, blk_byte_now;
  assign blk_byte     = hw_t ? cfg_t1[8*hw_off +: 8] : cfg_t0[8*hw_off +: 8];
  assign blk_byte_now = p_cfg_t ? cfg_t1[8*p_off +: 8] : cfg_t0[8*p_off +: 8];

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      p_ok <= 1'b0; p_srst <= 1'b0; p_busy <= 1'b0; p_rej <= 1'b0; p_cfg_rej <= 1'b0;
      p_cfg_t <= 1'b0; p_drop <= 1'b0; p_push <= '0; p_mwe <= '0; p_lerr <= '0; p_w1c <= '0;
      p_off <= '0; p_blk_byte <= '0;
      for (int i = 0; i < 4; i++) begin p_cnt[i] <= '0; p_mem[i] <= '0; end
    end else begin
      p_ok   <= 1'b1;
      p_srst <= srst;
      p_busy <= busy;
      p_rej  <= busy && (hop_imem_we || hop_imem_re || hop_dmem_we || hop_dmem_re);
      p_drop <= |dut.h2t_drop;
      p_push <= hop_push;
      p_lerr <= linkerr;
      p_w1c  <= (hop_cfg_we && hop_cfg_addr == 8'h04) ? hop_cfg_wdata[3:0] : 4'h0;
      p_cfg_rej  <= hw_blk && blk_busy;
      p_cfg_t    <= hw_t;
      p_off      <= hw_off;
      p_blk_byte <= blk_byte;
      p_mwe      <= {cfg_we && cfg_thread, cfg_we && !cfg_thread};
      for (int i = 0; i < 4; i++) begin p_cnt[i] <= cnt[i]; p_mem[i] <= mem[i]; end
    end
  end

  always_comb if (rst_n) begin
    // ---- FIFO-03: registered status consistent --------------------------------
    assert (h2t_count_t0 <= 4'd8 && h2t_count_t1 <= 4'd8);
    assert (t2h_count_t0 <= 4'd8 && t2h_count_t1 <= 4'd8);
    assert (dut.h2t_empty0 == (h2t_count_t0 == 0) && dut.h2t_full0 == (h2t_count_t0 == 8));
    assert (dut.h2t_empty1 == (h2t_count_t1 == 0) && dut.h2t_full1 == (h2t_count_t1 == 8));
    assert (dut.t2h_empty0 == (t2h_count_t0 == 0) && dut.t2h_full0 == (t2h_count_t0 == 8));
    assert (dut.t2h_empty1 == (t2h_count_t1 == 0) && dut.t2h_full1 == (t2h_count_t1 == 8));

    // ---- IMEM-02/03, D3: rejected host operations never reach the memories ---------
    if (busy) assert (!dut.u_cl.imem_host_we && !dut.u_cl.imem_host_re &&
                      !dut.u_cl.dmem_host_we && !dut.u_cl.dmem_host_sel);
  end

  always_comb if (rst_n && p_ok) begin
    for (int t = 0; t < 2; t++) begin
      // ---- HL-05: FIFO t grows and its storage changes only on a push to t ---------
      if (!p_push[t]) assert (cnt[t] <= p_cnt[t] && mem[t] == p_mem[t]);
    end
    // ---- HL-05: a dropped push sets OVERFLOW ------------------------------------
    if (p_drop) assert (linkerr[1]);
    if (p_rej) assert (linkerr[2]);                         // IMEM_REJECTED
    // ---- LINKERR bits are sticky until W1C ------------------------------------------
    for (int i = 0; i < 4; i++)
      if (p_lerr[i] && !linkerr[i]) assert (p_w1c[i]);
    // ---- FIFO-04: soft reset clears all four FIFOs --------------------------------
    if (p_srst) assert (cnt[0] == 0 && cnt[1] == 0 && cnt[2] == 0 && cnt[3] == 0);
    // ---- CFG-02: a host write to an enabled block changes nothing there --------------
    if (p_cfg_rej && !p_mwe[p_cfg_t]) assert (blk_byte_now == p_blk_byte);
  end

  // CFG-02: ... and raises ERR.CFG of that thread (offsets 0x00-0x1D all have storage)
  always_comb if (rst_n) begin
    if (hw_blk && blk_busy) assert (err_t);
    if (dut.cfg_err_set[0]) assert (hw_blk && !hw_t && (enable_w[0] || enable_r[0]));
    if (dut.cfg_err_set[1]) assert (hw_blk && hw_t && (enable_w[1] || enable_r[1]));
  end

  // covers
  always_comb if (rst_n && p_ok) begin
    cover (p_drop && linkerr[1]);
    cover (p_srst && p_cnt[2] != 0);
    cover (p_cfg_rej);
    cover (h2t_count_t1 == 4'd8 && hop_push[1] && fifo_pop[1]);
  end

  logic _unused;
  assign _unused = &{1'b0, ctrl, fifo_push, p_busy};
endmodule
