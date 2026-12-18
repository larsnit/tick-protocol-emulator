// Timing wrapper for CORE-14 (X-stage path <= 12 ns, slow corner): the core
// and the data memory with every other input taken from a flop, as in the
// chip (SYS-04: lanes, FIFOs, pins, configuration and the IMEM read are
// registers), and every output into a flop. Synthesis only, not part of the
// design.
import tk2_pkg::*;

module tk2_core_sta (
  input  logic         clk,
  input  logic         rst_n,
  input  logic [767:0] din,
  output logic [255:0] dout
);
  logic [767:0] q;
  always_ff @(posedge clk) q <= din;

  logic [7:0] dmem_rdata, dmem_wdata, push_data, cfg_wdata;
  logic [5:0] dmem_addr;
  logic dmem_we, cfg_we, cfg_thread, parity, x_valid;
  logic [1:0] fifo_pop, fifo_push, push_tag, enable_r, sig;
  logic [3:0] cfg_spr;
  logic [6:0] imem_raddr;
  lane_req_t req_t0, req_t1;
  thread_st_t st_t0, st_t1;

  tk2_core u_core (
    .clk, .rst_n, .run(q[0]), .enable_w(q[2:1]), .cfg_t0(q[258:3]), .cfg_t1(q[514:259]),
    .cfg_ok(q[516:515]), .cfg_err_set(q[700:699]), .lane_t0(lane_out_t'(q[575:517])), .lane_t1(lane_out_t'(q[634:576])),
    .map_lose_t0(q[638:635]), .map_lose_t1(q[642:639]), .h2t_empty(q[644:643]),
    .t2h_full(q[646:645]), .h2t_byte_t0(q[654:647]), .h2t_byte_t1(q[662:655]),
    .h2t_last(q[664:663]), .h2t_cmd(q[666:665]), .vis_raw(q[674:667]), .vis_filt(q[682:675]),
    .imem_rdata(q[698:683]), .imem_raddr, .dmem_addr, .dmem_rdata, .dmem_we, .dmem_wdata,
    .fifo_pop, .fifo_push, .push_tag, .push_data, .cfg_we, .cfg_thread, .cfg_spr, .cfg_wdata,
    .enable_r, .req_t0, .req_t1, .sig, .st_t0, .st_t1, .parity, .x_valid
  );
  tk2_dmem u_dmem (
    .clk, .core_addr(dmem_addr), .core_we(dmem_we), .core_wdata(dmem_wdata), .host_sel(1'b0),
    .host_addr(6'd0), .host_we(1'b0), .host_wdata(8'd0), .rdata(dmem_rdata)
  );

  always_ff @(posedge clk)
    dout <= {104'd0, imem_raddr, fifo_pop, fifo_push, push_tag, push_data, cfg_we, cfg_thread,
             cfg_spr, cfg_wdata, dmem_we, dmem_addr, dmem_wdata, x_valid, req_t0, req_t1};
endmodule
