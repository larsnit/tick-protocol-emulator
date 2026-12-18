// Tick v2 full chip (gate 3): SPI host link (tk2_hl_byte + tk2_hl_cmd) on top
// of tk2_soc, with the Tiny Tapeout pinout (requirements 0.2.8 SYS pinout,
// HL-01, TMR-10):
//   ui[0] SCLK, ui[1] MOSI, ui[2] CS_n, ui[7:3] reserved;
//   uo[0] MISO, uo[1] IRQ, uo[2] RUN, uo[3] ERR, uo[4] MISS(T0), uo[5] TICK(T0),
//   uo[6] MISS(T1), uo[7] TICK(T1);
//   uio[7:0] protocol pins.
// The tt_um_* wrapper name stays with v1 until v1 is retired; this module has
// the same ports.
import tk2_pkg::*;

module tk2_chip (
  input  logic [7:0] ui_in,
  output logic [7:0] uo_out,
  input  logic [7:0] uio_in,
  output logic [7:0] uio_out,
  output logic [7:0] uio_oe,
  input  logic       ena,
  input  logic       clk,
  input  logic       rst_n
);
  logic       cs_fall, cs_rise, active, byte_done, miso;
  logic [7:0] rx_byte, status, tx_byte;
  logic [2:0] bit_cnt;

  logic [1:0]  hop_push, hop_pull;
  logic [7:0]  hop_push_byte;
  logic        hop_push_last, hop_push_cmd;
  logic        hop_cfg_we, hop_cfg_re;
  logic [7:0]  hop_cfg_addr, hop_cfg_wdata, hop_cfg_raddr, cfg_rdata;
  logic        hop_imem_we, hop_imem_re;
  logic [6:0]  hop_imem_addr;
  logic [15:0] hop_imem_wdata, imem_rdata;
  logic        hop_dmem_we, hop_dmem_re;
  logic [5:0]  hop_dmem_addr;
  logic [7:0]  hop_dmem_wdata, dmem_rdata;
  logic [3:0]  hop_linkerr_set;
  logic [9:0]  t2h_head_t0, t2h_head_t1;
  logic [1:0]  t2h_empty, h2t_full, st_miss, st_tick, enable_w, enable_r;
  logic        st_run, st_err, st_irq, st_linkerr;

  tk2_hl_byte u_byte (
    .clk, .rst_n, .sclk_i(ui_in[0]), .mosi_i(ui_in[1]), .cs_n_i(ui_in[2]), .miso,
    .cs_fall, .cs_rise, .active, .byte_done, .rx_byte, .status, .tx_byte, .bit_cnt
  );

  /* verilator lint_off PINCONNECTEMPTY */
  tk2_hl_cmd u_cmd (
    .clk, .rst_n, .cs_fall, .cs_rise, .byte_done, .rx_byte, .status, .tx_byte,
    .st_run, .st_irq, .st_err, .st_linkerr, .busy(|(enable_w | enable_r)),
    .t2h_empty, .h2t_full, .t2h_head_t0, .t2h_head_t1,
    .hop_push, .hop_push_byte, .hop_push_last, .hop_push_cmd, .hop_pull,
    .hop_cfg_we, .hop_cfg_re, .hop_cfg_addr, .hop_cfg_wdata, .hop_cfg_raddr, .cfg_rdata,
    .hop_imem_we, .hop_imem_re, .hop_imem_addr, .hop_imem_wdata, .imem_rdata,
    .hop_dmem_we, .hop_dmem_re, .hop_dmem_addr, .hop_dmem_wdata, .dmem_rdata,
    .hop_linkerr_set, .f_state(), .f_cmd(), .f_unit_open(), .f_hold_valid()
  );

  tk2_soc u_soc (
    .clk, .rst_n, .pad_in(uio_in), .pad_out(uio_out), .pad_oe(uio_oe),
    .hop_push, .hop_push_byte_t0(hop_push_byte), .hop_push_byte_t1(hop_push_byte),
    .hop_push_last({2{hop_push_last}}), .hop_push_cmd({2{hop_push_cmd}}), .hop_pull,
    .hop_cfg_we, .hop_cfg_addr, .hop_cfg_wdata, .hop_cfg_raddr, .cfg_rdata,
    .hop_imem_we, .hop_imem_re, .hop_imem_addr, .hop_imem_wdata, .imem_rdata,
    .hop_dmem_we, .hop_dmem_re, .hop_dmem_addr, .hop_dmem_wdata, .dmem_rdata,
    .hop_linkerr_set, .t2h_head_t0, .t2h_head_t1, .t2h_empty, .h2t_full,
    .st_run, .st_err, .st_irq, .st_linkerr, .st_miss, .st_tick,
    .st_t0(), .st_t1(), .parity(), .enable_r, .req_t0(), .req_t1(), .sig(),
    .lane_t0(), .lane_t1(), .map_lose_t0(), .map_lose_t1(), .cfg_ok(), .vis_raw(),
    .vis_filt(), .dbg_cycle(), .cfg_t0(), .cfg_t1(), .enable_w, .ctrl(), .linkerr(),
    .f_h2t_mem_t0(), .f_h2t_mem_t1(), .f_t2h_mem_t0(), .f_t2h_mem_t1(),
    .f_h2t_rd_t0(), .f_h2t_rd_t1(), .f_t2h_rd_t0(), .f_t2h_rd_t1(),
    .h2t_count_t0(), .h2t_count_t1(), .t2h_count_t0(), .t2h_count_t1(),
    .fifo_pop(), .fifo_push(), .push_tag(), .push_data(), .cfg_we(), .cfg_thread(),
    .cfg_spr(), .cfg_wdata(), .dmem_we(), .dmem_addr(), .dmem_wdata(), .x_valid()
  );
  /* verilator lint_on PINCONNECTEMPTY */

  assign uo_out = {st_tick[1], st_miss[1], st_tick[0], st_miss[0], st_err, st_run, st_irq, miso};

  logic _unused;
  assign _unused = &{1'b0, ena, ui_in[7:3], active, bit_cnt, hop_cfg_re};

endmodule
