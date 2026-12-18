// Tick v2 gate-2 top: core + IMEM + DMEM + the two lanes and the pin unit
// (requirements 0.2.8 §4–§8). Configuration storage, FIFOs and the host link
// are gate 3; their registered outputs are ports here, driven by the shadow
// harness from the ISS (configuration bytes, FIFO status and head) and the
// host memory ports.
import tk2_pkg::*;

module tk2_cluster (
  input  logic                            clk,
  input  logic                            rst_n,
  input  logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t0,
  input  logic [8*tk2_pkg::CFG_BYTES-1:0] cfg_t1,
  input  logic [1:0]                      enable_w,
  input  logic [1:0]                      cfg_err_set,   // CFG-02 (gate 3: tk2_cfg)
  input  logic                            run,
  input  logic [tk2_pkg::N_PHYS-1:0]      pad_in,
  // FIFO block (gate 3): registered status and head
  input  logic [1:0]                      h2t_empty,
  input  logic [1:0]                      t2h_full,
  input  logic [7:0]                      h2t_byte_t0,
  input  logic [7:0]                      h2t_byte_t1,
  input  logic [1:0]                      h2t_last,
  input  logic [1:0]                      h2t_cmd,
  // host memory ports (gate 3)
  input  logic                            imem_host_re,
  input  logic                            imem_host_we,
  input  logic [6:0]                      imem_host_addr,
  input  logic [15:0]                     imem_host_wdata,
  output logic [15:0]                     imem_rdata,
  input  logic                            dmem_host_sel,
  input  logic [5:0]                      dmem_host_addr,
  input  logic                            dmem_host_we,
  input  logic [7:0]                      dmem_host_wdata,
  output logic [7:0]                      dmem_rdata,
  // core strobes to the FIFO / configuration blocks
  output logic [1:0]                      fifo_pop,
  output logic [1:0]                      fifo_push,
  output logic [1:0]                      push_tag,
  output logic [7:0]                      push_data,
  output logic                            cfg_we,
  output logic                            cfg_thread,
  output logic [3:0]                      cfg_spr,
  output logic [7:0]                      cfg_wdata,
  output logic                            dmem_we,
  output logic [5:0]                      dmem_addr,
  output logic [7:0]                      dmem_wdata,
  // observation
  output tk2_pkg::thread_st_t             st_t0,
  output tk2_pkg::thread_st_t             st_t1,
  output logic                            parity,
  output logic                            x_valid,
  output logic [1:0]                      enable_r,
  output tk2_pkg::lane_req_t              req_t0,
  output tk2_pkg::lane_req_t              req_t1,
  output logic [1:0]                      sig,
  output tk2_pkg::lane_out_t              lane_t0,
  output tk2_pkg::lane_out_t              lane_t1,
  output logic [tk2_pkg::N_LP-1:0]        map_lose_t0,
  output logic [tk2_pkg::N_LP-1:0]        map_lose_t1,
  output logic [1:0]                      cfg_ok,
  output logic [tk2_pkg::N_PHYS-1:0]      pad_out,
  output logic [tk2_pkg::N_PHYS-1:0]      pad_oe,
  output logic [tk2_pkg::N_PHYS-1:0]      vis_raw,
  output logic [tk2_pkg::N_PHYS-1:0]      vis_filt,
  output logic [15:0]                     dbg_cycle
);

  logic [6:0]  imem_raddr;
  logic [15:0] imem_q;
  logic [7:0]  dmem_q;
  logic [5:0]  core_daddr;

  assign imem_rdata = imem_q;
  assign dmem_rdata = dmem_q;
  assign dmem_addr  = core_daddr;

  tk2_imem #(.LATCH(1'b0)) u_imem (  // flip-flops: the latch array (G2-Q2) broke routing in gate 4
    .clk, .rst_n, .fetch_addr(imem_raddr), .host_re(imem_host_re), .host_we(imem_host_we),
    .host_addr(imem_host_addr), .host_wdata(imem_host_wdata), .rdata(imem_q)
  );

  tk2_dmem u_dmem (
    .clk, .core_addr(core_daddr), .core_we(dmem_we), .core_wdata(dmem_wdata),
    .host_sel(dmem_host_sel), .host_addr(dmem_host_addr), .host_we(dmem_host_we),
    .host_wdata(dmem_host_wdata), .rdata(dmem_q)
  );

  tk2_core u_core (
    .clk, .rst_n, .run, .enable_w, .cfg_t0, .cfg_t1, .cfg_ok, .cfg_err_set, .lane_t0, .lane_t1,
    .map_lose_t0, .map_lose_t1, .h2t_empty, .t2h_full, .h2t_byte_t0, .h2t_byte_t1,
    .h2t_last, .h2t_cmd, .vis_raw, .vis_filt, .imem_rdata(imem_q), .imem_raddr,
    .dmem_addr(core_daddr), .dmem_rdata(dmem_q), .dmem_we, .dmem_wdata,
    .fifo_pop, .fifo_push, .push_tag, .push_data, .cfg_we, .cfg_thread, .cfg_spr,
    .cfg_wdata, .enable_r, .req_t0, .req_t1, .sig, .st_t0, .st_t1, .parity, .x_valid
  );

  tk2_lanes u_lanes (
    .clk, .rst_n, .cfg_t0, .cfg_t1, .req_t0, .req_t1, .enable_w, .enable_r, .sig,
    .h2t_empty, .t2h_full, .run, .pad_in, .lane_t0, .lane_t1, .map_lose_t0,
    .map_lose_t1, .cfg_ok, .pad_out, .pad_oe, .vis_raw, .vis_filt, .dbg_cycle
  );

endmodule
