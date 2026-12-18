// Tick v2 gate-3 SoC: everything below the SPI host link (requirements
// 0.2.8 §4-§10): the gate-2 cluster, configuration storage (tk2_cfg) and the
// four host FIFOs (tk2_fifo), behind a host-operation port. The command layer
// of the host link (tk2_hl_cmd) drives the port; the shadow harness drives it
// from the ISS host operations.
//
// Host-operation port: at most one operation of each kind per cycle; each
// acts at the clock edge, as the ISS commits host operations.
// IMEM and DMEM operations while any thread is enabled (ENABLE register or
// registered enable) are rejected with LINKERR.IMEM_REJECTED (IMEM-02/03,
// decision D3; open question G3-Q2 for DMEM).
import tk2_pkg::*;

module tk2_soc (
  input  logic                       clk,
  input  logic                       rst_n,
  input  logic [tk2_pkg::N_PHYS-1:0] pad_in,
  output logic [tk2_pkg::N_PHYS-1:0] pad_out,
  output logic [tk2_pkg::N_PHYS-1:0] pad_oe,
  // host operations
  input  logic [1:0]  hop_push,
  input  logic [7:0]  hop_push_byte_t0,
  input  logic [7:0]  hop_push_byte_t1,
  input  logic [1:0]  hop_push_last,
  input  logic [1:0]  hop_push_cmd,
  input  logic [1:0]  hop_pull,
  input  logic        hop_cfg_we,
  input  logic [7:0]  hop_cfg_addr,
  input  logic [7:0]  hop_cfg_wdata,
  input  logic [7:0]  hop_cfg_raddr,
  output logic [7:0]  cfg_rdata,
  input  logic        hop_imem_we,
  input  logic        hop_imem_re,
  input  logic [6:0]  hop_imem_addr,
  input  logic [15:0] hop_imem_wdata,
  output logic [15:0] imem_rdata,
  input  logic        hop_dmem_we,
  input  logic        hop_dmem_re,
  input  logic [5:0]  hop_dmem_addr,
  input  logic [7:0]  hop_dmem_wdata,
  output logic [7:0]  dmem_rdata,
  input  logic [3:0]  hop_linkerr_set,   // BADCMD / ABORTED from the link
  // FIFO heads and status for PULL / STATUS
  output logic [9:0]  t2h_head_t0,       // {tag, data}
  output logic [9:0]  t2h_head_t1,
  output logic [1:0]  t2h_empty,
  output logic [1:0]  h2t_full,
  // chip status (SYS-01 uo pins, STATUS byte)
  output logic        st_run,
  output logic        st_err,
  output logic        st_irq,
  output logic        st_linkerr,
  output logic [1:0]  st_miss,
  output logic [1:0]  st_tick,
  // observation
  output tk2_pkg::thread_st_t st_t0,
  output tk2_pkg::thread_st_t st_t1,
  output logic        parity,
  output logic [1:0]  enable_r,
  output tk2_pkg::lane_req_t req_t0,
  output tk2_pkg::lane_req_t req_t1,
  output logic [1:0]  sig,
  output tk2_pkg::lane_out_t lane_t0,
  output tk2_pkg::lane_out_t lane_t1,
  output logic [tk2_pkg::N_LP-1:0] map_lose_t0,
  output logic [tk2_pkg::N_LP-1:0] map_lose_t1,
  output logic [1:0]  cfg_ok,
  output logic [tk2_pkg::N_PHYS-1:0] vis_raw,
  output logic [tk2_pkg::N_PHYS-1:0] vis_filt,
  output logic [15:0] dbg_cycle,
  output logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t0,
  output logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t1,
  output logic [1:0]  enable_w,
  output logic [5:0]  ctrl,
  output logic [3:0]  linkerr,
  output logic [79:0] f_h2t_mem_t0, f_h2t_mem_t1, f_t2h_mem_t0, f_t2h_mem_t1,
  output logic [2:0]  f_h2t_rd_t0, f_h2t_rd_t1, f_t2h_rd_t0, f_t2h_rd_t1,
  output logic [3:0]  h2t_count_t0, h2t_count_t1, t2h_count_t0, t2h_count_t1,
  // core strobes (observation)
  output logic [1:0]  fifo_pop,
  output logic [1:0]  fifo_push,
  output logic [1:0]  push_tag,
  output logic [7:0]  push_data,
  output logic        cfg_we,
  output logic        cfg_thread,
  output logic [3:0]  cfg_spr,
  output logic [7:0]  cfg_wdata,
  output logic        dmem_we,
  output logic [5:0]  dmem_addr,
  output logic [7:0]  dmem_wdata,
  output logic        x_valid
);
  logic        run, soft_reset;
  logic [1:0]  cfg_err_set, h2t_empty, t2h_full, h2t_drop;
  logic [9:0]  h2t_head_t0, h2t_head_t1;
  logic        h2t_full0, h2t_full1, t2h_full0, t2h_full1, h2t_empty0, h2t_empty1;
  logic        t2h_empty0, t2h_empty1;
  logic        busy, imem_rej, dmem_rej;
  logic [3:0]  lerr_set;

  assign busy     = |(enable_w | enable_r);
  assign imem_rej = (hop_imem_we || hop_imem_re) && busy;
  assign dmem_rej = (hop_dmem_we || hop_dmem_re) && busy;
  assign lerr_set = hop_linkerr_set | {1'b0, imem_rej || dmem_rej, |h2t_drop, 1'b0};

  tk2_cfg u_cfg (
    .clk, .rst_n, .h_we(hop_cfg_we), .h_addr(hop_cfg_addr), .h_wdata(hop_cfg_wdata),
    .h_raddr(hop_cfg_raddr), .h_rdata(cfg_rdata), .m_we(cfg_we), .m_thread(cfg_thread),
    .m_spr(cfg_spr), .m_wdata(cfg_wdata), .enable_r, .h2t_count_t0, .h2t_count_t1,
    .t2h_count_t0, .t2h_count_t1, .linkerr_set(lerr_set), .cfg_t0, .cfg_t1, .enable_w,
    .run, .ctrl, .linkerr, .cfg_err_set, .soft_reset
  );

  // h2t entries {cmd, last, byte}; t2h entries {tag, data}
  tk2_fifo u_h2t0 (.clk, .rst_n, .clear(soft_reset), .push(hop_push[0]),
    .wdata({hop_push_cmd[0], hop_push_last[0], hop_push_byte_t0}), .pop(fifo_pop[0]),
    .head(h2t_head_t0), .count(h2t_count_t0), .empty(h2t_empty0), .full(h2t_full0),
    .drop(h2t_drop[0]), .f_mem(f_h2t_mem_t0), .f_rd(f_h2t_rd_t0));
  tk2_fifo u_h2t1 (.clk, .rst_n, .clear(soft_reset), .push(hop_push[1]),
    .wdata({hop_push_cmd[1], hop_push_last[1], hop_push_byte_t1}), .pop(fifo_pop[1]),
    .head(h2t_head_t1), .count(h2t_count_t1), .empty(h2t_empty1), .full(h2t_full1),
    .drop(h2t_drop[1]), .f_mem(f_h2t_mem_t1), .f_rd(f_h2t_rd_t1));
  /* verilator lint_off PINCONNECTEMPTY */
  tk2_fifo u_t2h0 (.clk, .rst_n, .clear(soft_reset), .push(fifo_push[0]),
    .wdata({push_tag, push_data}), .pop(hop_pull[0]), .head(t2h_head_t0),
    .count(t2h_count_t0), .empty(t2h_empty0), .full(t2h_full0), .drop(),
    .f_mem(f_t2h_mem_t0), .f_rd(f_t2h_rd_t0));
  tk2_fifo u_t2h1 (.clk, .rst_n, .clear(soft_reset), .push(fifo_push[1]),
    .wdata({push_tag, push_data}), .pop(hop_pull[1]), .head(t2h_head_t1),
    .count(t2h_count_t1), .empty(t2h_empty1), .full(t2h_full1), .drop(),
    .f_mem(f_t2h_mem_t1), .f_rd(f_t2h_rd_t1));
  /* verilator lint_on PINCONNECTEMPTY */

  assign h2t_empty = {h2t_empty1, h2t_empty0};
  assign t2h_full  = {t2h_full1, t2h_full0};
  assign t2h_empty = {t2h_empty1, t2h_empty0};
  assign h2t_full  = {h2t_full1, h2t_full0};

  tk2_cluster u_cl (
    .clk, .rst_n, .cfg_t0, .cfg_t1, .enable_w, .cfg_err_set, .run, .pad_in,
    .h2t_empty, .t2h_full, .h2t_byte_t0(h2t_head_t0[7:0]), .h2t_byte_t1(h2t_head_t1[7:0]),
    .h2t_last({h2t_head_t1[8], h2t_head_t0[8]}), .h2t_cmd({h2t_head_t1[9], h2t_head_t0[9]}),
    .imem_host_re(hop_imem_re && !busy), .imem_host_we(hop_imem_we && !busy),
    .imem_host_addr(hop_imem_addr), .imem_host_wdata(hop_imem_wdata), .imem_rdata,
    .dmem_host_sel((hop_dmem_we || hop_dmem_re) && !busy), .dmem_host_addr(hop_dmem_addr),
    .dmem_host_we(hop_dmem_we && !busy), .dmem_host_wdata(hop_dmem_wdata), .dmem_rdata,
    .fifo_pop, .fifo_push, .push_tag, .push_data, .cfg_we, .cfg_thread, .cfg_spr, .cfg_wdata,
    .dmem_we, .dmem_addr, .dmem_wdata, .st_t0, .st_t1, .parity, .x_valid, .enable_r,
    .req_t0, .req_t1, .sig, .lane_t0, .lane_t1, .map_lose_t0, .map_lose_t1, .cfg_ok,
    .pad_out, .pad_oe, .vis_raw, .vis_filt, .dbg_cycle
  );

  // Status (ISS Chip.uo_status): ERR = any thread's ERR byte non-zero.
  logic err0, err1, rx_any;
  assign err0 = st_t0.ill || st_t0.cfg_err || st_t0.map_err || st_t0.under ||
                lane_t0.arb || lane_t0.overrun || lane_t0.miss;
  assign err1 = st_t1.ill || st_t1.cfg_err || st_t1.map_err || st_t1.under ||
                lane_t1.arb || lane_t1.overrun || lane_t1.miss;
  assign rx_any     = !(t2h_empty0 && t2h_empty1);
  assign st_run     = run;
  assign st_err     = err0 || err1;
  assign st_linkerr = |linkerr;
  // IRQ (host link v0.2) with the per-thread RX enables of HL-06 (CTRL[5:4]).
  assign st_irq = (ctrl[2] && rx_any) || (ctrl[4] && !t2h_empty0) || (ctrl[5] && !t2h_empty1) ||
                  (ctrl[3] && (st_err || st_linkerr));
  assign st_miss = {lane_t1.miss, lane_t0.miss};
  assign st_tick = {lane_t1.tick, lane_t0.tick};

endmodule
