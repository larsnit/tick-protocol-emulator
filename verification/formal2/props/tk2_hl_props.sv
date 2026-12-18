// Formal properties of the SPI host link (gate 3): byte layer + command layer
// with every input free (SPI pins in any sequence, at any speed; chip status,
// FIFO heads and read data free). HL-01, HL-05, IMEM-04 and the v1 host-link
// properties carried over (verification/formal/host_link_formal_top.sv).
module tk2_hl_ftop (
  input logic        clk,
  input logic        rst_n,
  input logic        sclk_i,
  input logic        mosi_i,
  input logic        cs_n_i,
  input logic        st_run,
  input logic        st_irq,
  input logic        st_err,
  input logic        st_linkerr,
  input logic        busy,
  input logic [1:0]  t2h_empty,
  input logic [1:0]  h2t_full,
  input logic [9:0]  t2h_head_t0,
  input logic [9:0]  t2h_head_t1,
  input logic [7:0]  cfg_rdata,
  input logic [15:0] imem_rdata,
  input logic [7:0]  dmem_rdata
);
  logic       miso, cs_fall, cs_rise, active, byte_done;
  logic [7:0] rx_byte, status, tx_byte;
  logic [2:0] bit_cnt;
  logic [1:0] hop_push, hop_pull;
  logic [7:0] hop_push_byte, hop_cfg_addr, hop_cfg_wdata, hop_cfg_raddr, hop_dmem_wdata;
  logic       hop_push_last, hop_push_cmd, hop_cfg_we, hop_cfg_re;
  logic       hop_imem_we, hop_imem_re, hop_dmem_we, hop_dmem_re;
  logic [6:0] hop_imem_addr;
  logic [15:0] hop_imem_wdata;
  logic [5:0] hop_dmem_addr;
  logic [3:0] hop_linkerr_set;
  logic [2:0] f_state;
  logic [7:0] f_cmd;
  logic       f_unit_open, f_hold_valid;

  tk2_hl_byte u_byte (.*);
  tk2_hl_cmd  u_cmd (.*);

  // one reset, in the first cycle
  logic past_ok = 1'b0;
  always_ff @(posedge clk) past_ok <= 1'b1;
  always_comb assume (rst_n == past_ok);

  localparam logic [2:0] S_IDLE = 3'd0, S_CMD = 3'd1, S_ARG = 3'd2, S_DUMMY = 3'd3,
                         S_DATA = 3'd4, S_IGNORE = 3'd5;

  logic is_push, is_pull, idle_q;
  assign is_push = f_cmd[7:3] == 5'b00010;
  assign is_pull = f_cmd[7:1] == 7'b0010000;

  always_comb if (rst_n) begin
    // ---- structure --------------------------------------------------------------
    assert (f_state <= S_IGNORE);
    if (f_hold_valid) assert (is_push && (f_state == S_DATA));
    if (cs_fall || cs_rise) assert (!byte_done);
    assert (!(cs_fall && cs_rise));

    // ---- HL-05: a PUSH to thread t changes only FIFO t ------------------------------
    assert (hop_push != 2'b11);
    if (hop_push[0]) assert (is_push && !f_cmd[2]);
    if (hop_push[1]) assert (is_push && f_cmd[2]);
    if (|hop_push) assert (hop_push_cmd == f_cmd[1] && hop_push_byte == u_cmd.hold_byte);
    // LAST only on the byte pushed at CS_n rise, and only if command bit 0 is set
    if (|hop_push && hop_push_last) assert (cs_rise && f_cmd[0]);

    // ---- PULL: consumes only after the DATA byte of a valid pair -----------------------
    assert (hop_pull != 2'b11);
    if (|hop_pull) begin
      assert (is_pull && byte_done && f_state == S_DATA && u_cmd.pull_data_ph && u_cmd.pull_valid);
      assert (hop_pull[f_cmd[0]]);
    end

    // ---- IMEM-04: never half a word; IMEM/DMEM/CFG strobes belong to their command ----
    if (hop_imem_we) assert (f_cmd == 8'h03 && byte_done && f_state == S_DATA && u_cmd.hi_phase);
    if (hop_imem_re) assert (f_cmd == 8'h04 && byte_done);
    if (hop_dmem_we) assert (f_cmd == 8'h05 && byte_done && f_state == S_DATA);
    if (hop_dmem_re) assert (f_cmd == 8'h06 && byte_done);
    if (hop_cfg_re) assert (f_cmd == 8'h02 && byte_done);
    // CTRL (0x01) is written only at CS_n rise (RUN never starts mid-frame)
    if (hop_cfg_we && hop_cfg_addr == 8'h01) assert (cs_rise && f_cmd == 8'h01);
    if (hop_cfg_we && !cs_rise) assert (f_cmd == 8'h01 && byte_done && f_state == S_DATA);

    // ---- link errors ---------------------------------------------------------------
    if (hop_linkerr_set[0]) assert (byte_done && f_state == S_CMD);       // BADCMD
    if (hop_linkerr_set[3]) assert (cs_rise && f_unit_open);              // ABORTED
    assert (!hop_linkerr_set[1] && !hop_linkerr_set[2]);                  // tk2_soc's bits
    if (f_unit_open) assert (f_state == S_DATA &&
                             (f_cmd == 8'h03 || f_cmd == 8'h04 || is_pull));

    // ---- HL-01: STATUS bits 1:0 are fixed (live-chip marker) -------------------------
    assert (status[1:0] == 2'b01);
    // MISO is low from the cycle after CS_n rise until the next CS_n fall
    if (idle_q) assert (!miso);
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) idle_q <= 1'b1;
    else if (cs_fall) idle_q <= 1'b0;
    else if (cs_rise) idle_q <= 1'b1;
  end

  // ---- covers ---------------------------------------------------------------------------
  always_comb if (rst_n) begin
    cover (hop_push[1] && hop_push_last);
    cover (|hop_pull);
    cover (hop_imem_we);
    cover (hop_cfg_we && hop_cfg_addr == 8'h01);
    cover (hop_linkerr_set[3]);
    cover (hop_dmem_re);
  end

  logic _unused;
  assign _unused = &{1'b0, hop_push_byte, hop_cfg_wdata, hop_cfg_raddr, hop_dmem_wdata,
                     hop_imem_addr, hop_imem_wdata, hop_dmem_addr, tx_byte, bit_cnt, rx_byte};
endmodule
