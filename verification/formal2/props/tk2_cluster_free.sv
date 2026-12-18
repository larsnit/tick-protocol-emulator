// Formal stub of tk2_cluster for the SoC proof (tk2_soc_props.sv): same ports,
// outputs unconstrained. GENERATED from src/v2/tk2_cluster.sv (port list).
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
  // Every output is a free input of tk2_soc_ftop (fr_<name>), in every cycle:
  // the SoC properties hold for any behaviour of the cluster.
  assign imem_rdata = tk2_soc_ftop.fr_imem_rdata;
  assign dmem_rdata = tk2_soc_ftop.fr_dmem_rdata;
  assign fifo_pop = tk2_soc_ftop.fr_fifo_pop;
  assign fifo_push = tk2_soc_ftop.fr_fifo_push;
  assign push_tag = tk2_soc_ftop.fr_push_tag;
  assign push_data = tk2_soc_ftop.fr_push_data;
  assign cfg_we = tk2_soc_ftop.fr_cfg_we;
  assign cfg_thread = tk2_soc_ftop.fr_cfg_thread;
  assign cfg_spr = tk2_soc_ftop.fr_cfg_spr;
  assign cfg_wdata = tk2_soc_ftop.fr_cfg_wdata;
  assign dmem_we = tk2_soc_ftop.fr_dmem_we;
  assign dmem_addr = tk2_soc_ftop.fr_dmem_addr;
  assign dmem_wdata = tk2_soc_ftop.fr_dmem_wdata;
  assign st_t0 = tk2_soc_ftop.fr_st_t0;
  assign st_t1 = tk2_soc_ftop.fr_st_t1;
  assign parity = tk2_soc_ftop.fr_parity;
  assign x_valid = tk2_soc_ftop.fr_x_valid;
  assign enable_r = tk2_soc_ftop.fr_enable_r;
  assign req_t0 = tk2_soc_ftop.fr_req_t0;
  assign req_t1 = tk2_soc_ftop.fr_req_t1;
  assign sig = tk2_soc_ftop.fr_sig;
  assign lane_t0 = tk2_soc_ftop.fr_lane_t0;
  assign lane_t1 = tk2_soc_ftop.fr_lane_t1;
  assign map_lose_t0 = tk2_soc_ftop.fr_map_lose_t0;
  assign map_lose_t1 = tk2_soc_ftop.fr_map_lose_t1;
  assign cfg_ok = tk2_soc_ftop.fr_cfg_ok;
  assign pad_out = tk2_soc_ftop.fr_pad_out;
  assign pad_oe = tk2_soc_ftop.fr_pad_oe;
  assign vis_raw = tk2_soc_ftop.fr_vis_raw;
  assign vis_filt = tk2_soc_ftop.fr_vis_filt;
  assign dbg_cycle = tk2_soc_ftop.fr_dbg_cycle;
endmodule
