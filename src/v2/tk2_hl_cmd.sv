// Tick v2 host link, command layer (requirements 0.2.8 HL-01..HL-06, IMEM-02..04,
// D3; docs/isa.md "Host link (4-pin SPI)" v0.2 with the v2 commands of HL-02).
//
// Takes bytes from tk2_hl_byte and drives the host-operation port of tk2_soc.
// Every operation is a one-cycle strobe in the cycle the byte that completes it
// is seen (byte_done), or at CS_n rise; reads use the same cycle's read data
// (CFG, DMEM: combinational; IMEM: the shared fetch port, one cycle late, so
// IMEM words are fetched one byte ahead).
//
//   0x00 NOP          status poll
//   0x01 CFG_WRITE    ADDR, D0, D1, ...     auto-increment; CTRL acts at CS_n rise
//   0x02 CFG_READ     ADDR, dummy, D0, ...  auto-increment
//   0x03 IMEM_WRITE   WADDR, HI0, LO0, ...  word written after LO
//   0x04 IMEM_READ    WADDR, dummy, HI0, LO0, ...
//   0x05 DMEM_WRITE   ADDR, D0, D1, ...     (HL-02)
//   0x06 DMEM_READ    ADDR, dummy, D0, ...  (HL-02)
//   0x10-0x17 PUSH    bytes; [2] thread, [1] CMD, [0] LAST on the final byte
//   0x20/0x21 PULL    dummy, then TAGBYTE, DATA, ... from thread [0]
//   others            ignored until CS_n rise, LINKERR.BADCMD
//
// Rejections of IMEM/DMEM operations while a thread is enabled, CFG writes to
// an enabled thread (ERR.CFG) and FIFO overflow are decided in tk2_soc; this
// layer reports BADCMD and ABORTED (CS_n rise inside a multi-byte unit: an
// IMEM word, or a PULL TAGBYTE/DATA pair of a valid entry).
module tk2_hl_cmd (
  input  logic        clk,
  input  logic        rst_n,
  // byte layer
  input  logic        cs_fall,
  input  logic        cs_rise,
  input  logic        byte_done,
  input  logic [7:0]  rx_byte,
  output logic [7:0]  status,
  output logic [7:0]  tx_byte,
  // chip status
  input  logic        st_run,
  input  logic        st_irq,
  input  logic        st_err,
  input  logic        st_linkerr,
  input  logic        busy,              // a thread is enabled: IMEM/DMEM reads return 0
  input  logic [1:0]  t2h_empty,
  input  logic [1:0]  h2t_full,
  input  logic [9:0]  t2h_head_t0,
  input  logic [9:0]  t2h_head_t1,
  // host operations (tk2_soc)
  output logic [1:0]  hop_push,
  output logic [7:0]  hop_push_byte,     // same byte for both threads
  output logic        hop_push_last,
  output logic        hop_push_cmd,
  output logic [1:0]  hop_pull,
  output logic        hop_cfg_we,
  output logic        hop_cfg_re,        // observation only (the read is combinational)
  output logic [7:0]  hop_cfg_addr,
  output logic [7:0]  hop_cfg_wdata,
  output logic [7:0]  hop_cfg_raddr,
  input  logic [7:0]  cfg_rdata,
  output logic        hop_imem_we,
  output logic        hop_imem_re,
  output logic [6:0]  hop_imem_addr,
  output logic [15:0] hop_imem_wdata,
  input  logic [15:0] imem_rdata,
  output logic        hop_dmem_we,
  output logic        hop_dmem_re,
  output logic [5:0]  hop_dmem_addr,
  output logic [7:0]  hop_dmem_wdata,
  input  logic [7:0]  dmem_rdata,
  output logic [3:0]  hop_linkerr_set,   // [0] BADCMD, [3] ABORTED
  // observation (formal)
  output logic [2:0]  f_state,
  output logic [7:0]  f_cmd,
  output logic        f_unit_open,
  output logic        f_hold_valid
);
  typedef enum logic [2:0] {S_IDLE, S_CMD, S_ARG, S_DUMMY, S_DATA, S_IGNORE} st_e;

  localparam logic [7:0] C_NOP = 8'h00, C_CFG_W = 8'h01, C_CFG_R = 8'h02,
                         C_IMEM_W = 8'h03, C_IMEM_R = 8'h04,
                         C_DMEM_W = 8'h05, C_DMEM_R = 8'h06;

  st_e        state;
  logic [7:0] cmd, addr;
  logic       hi_phase;        // IMEM: HI byte of the current word done
  logic [7:0] hi_byte;
  logic [15:0] word_q;         // IMEM_READ: word being sent
  logic       word_ld;         // imem_rdata holds the word read last cycle
  logic       hold_valid;      // PUSH: byte held one byte time
  logic [7:0] hold_byte;
  logic       pull_t, pull_data_ph, pull_valid, tag_prep;
  logic [7:0] pull_data;
  logic       unit_open;
  logic       ctrl_pend;
  logic [7:0] ctrl_val;

  logic       is_push, in_data, in_dummy, in_arg, in_cmd;
  logic [7:0] addr_inc;
  logic [9:0] head;

  assign is_push  = cmd[7:3] == 5'b00010;
  assign in_cmd   = byte_done && state == S_CMD;
  assign in_arg   = byte_done && state == S_ARG;
  assign in_dummy = byte_done && state == S_DUMMY;
  assign in_data  = byte_done && state == S_DATA;
  assign addr_inc = addr + 8'd1;
  assign head     = pull_t ? t2h_head_t1 : t2h_head_t0;

  // STATUS, snapshotted by the byte layer on CS_n fall (HL-03: RX_AVAIL is any
  // thread's t2h FIFO; TX_FULL any h2t FIFO, open question G3-Q4).
  assign status = {st_run, st_irq, !(&t2h_empty), |h2t_full, st_err, st_linkerr, 2'b01};

  // ---- host operations (combinational strobes) ------------------------------
  always_comb begin
    hop_push = 2'b00; hop_push_byte = hold_byte; hop_push_last = 1'b0;
    hop_push_cmd = cmd[1];
    hop_pull = 2'b00;
    hop_cfg_we = 1'b0; hop_cfg_addr = addr; hop_cfg_wdata = rx_byte;
    hop_cfg_re = 1'b0; hop_cfg_raddr = addr;
    hop_imem_we = 1'b0; hop_imem_re = 1'b0; hop_imem_addr = addr[6:0];
    hop_imem_wdata = {hi_byte, rx_byte};
    hop_dmem_we = 1'b0; hop_dmem_re = 1'b0; hop_dmem_addr = addr[5:0];
    hop_dmem_wdata = rx_byte;
    hop_linkerr_set = 4'b0000;

    if (cs_rise) begin
      if (hold_valid) begin
        hop_push[cmd[2]] = 1'b1;
        hop_push_last    = cmd[0];
      end
      if (ctrl_pend) begin
        hop_cfg_we = 1'b1; hop_cfg_addr = 8'h01; hop_cfg_wdata = ctrl_val;
      end
      hop_linkerr_set[3] = unit_open;
    end

    if (in_cmd && !(rx_byte inside {[C_NOP:C_DMEM_R], [8'h10:8'h17], 8'h20, 8'h21}))
      hop_linkerr_set[0] = 1'b1;

    // IMEM_READ: fetch the first word after WADDR, the next one after each HI
    if (in_arg && cmd == C_IMEM_R) begin
      hop_imem_re = 1'b1; hop_imem_addr = rx_byte[6:0];
    end
    if (in_data && cmd == C_IMEM_R && !hi_phase) begin
      hop_imem_re = 1'b1; hop_imem_addr = addr_inc[6:0];
    end

    // CFG_READ / DMEM_READ: read for the next byte after the dummy and each data byte
    if ((in_dummy || in_data) && cmd == C_CFG_R) begin
      hop_cfg_re = 1'b1; hop_cfg_raddr = in_data ? addr_inc : addr;
    end
    if ((in_dummy || in_data) && cmd == C_DMEM_R) begin
      hop_dmem_re = 1'b1; hop_dmem_addr = in_data ? addr_inc[5:0] : addr[5:0];
    end

    if (in_data) begin
      if (cmd == C_CFG_W && addr != 8'h01) hop_cfg_we = 1'b1;
      if (cmd == C_DMEM_W) hop_dmem_we = 1'b1;
      if (cmd == C_IMEM_W && hi_phase) hop_imem_we = 1'b1;
      if (is_push && hold_valid) hop_push[cmd[2]] = 1'b1;
      if ((cmd == 8'h20 || cmd == 8'h21) && pull_data_ph && pull_valid) hop_pull[pull_t] = 1'b1;
    end
  end

  // ---- state ------------------------------------------------------------------
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      state <= S_IDLE; cmd <= '0; addr <= '0; tx_byte <= '0;
      hi_phase <= 1'b0; hi_byte <= '0; word_q <= '0; word_ld <= 1'b0;
      hold_valid <= 1'b0; hold_byte <= '0;
      pull_t <= 1'b0; pull_data_ph <= 1'b0; pull_valid <= 1'b0; tag_prep <= 1'b0;
      pull_data <= '0; unit_open <= 1'b0; ctrl_pend <= 1'b0; ctrl_val <= '0;
    end else begin
      word_ld  <= 1'b0;
      tag_prep <= 1'b0;
      if (word_ld) word_q <= busy ? 16'h0000 : imem_rdata;
      // PULL TAGBYTE: sampled the cycle after the request, so a pop in the
      // request cycle is already visible in the FIFO head.
      if (tag_prep) begin
        pull_valid <= !t2h_empty[pull_t];
        pull_data  <= head[7:0];
        tx_byte    <= t2h_empty[pull_t] ? 8'h00 : {1'b1, 5'b00000, head[9:8]};
      end

      if (cs_fall) begin
        state <= S_CMD; tx_byte <= 8'h00;
        hi_phase <= 1'b0; hold_valid <= 1'b0; pull_data_ph <= 1'b0;
        pull_valid <= 1'b0; unit_open <= 1'b0; ctrl_pend <= 1'b0;
      end else if (cs_rise) begin
        state <= S_IDLE; hold_valid <= 1'b0; unit_open <= 1'b0; ctrl_pend <= 1'b0;
        hi_phase <= 1'b0;
      end else if (byte_done) begin
        tx_byte <= 8'h00;
        unique case (state)
          S_CMD: begin
            cmd <= rx_byte;
            pull_t <= rx_byte[0];
            if (rx_byte == C_NOP)                           state <= S_IDLE;
            else if (rx_byte >= C_CFG_W && rx_byte <= C_DMEM_R) state <= S_ARG;
            else if (rx_byte[7:3] == 5'b00010)              state <= S_DATA;
            else if (rx_byte[7:1] == 7'b0010000)            state <= S_DUMMY;
            else                                            state <= S_IGNORE;
          end
          S_ARG: begin
            addr     <= rx_byte;
            hi_phase <= 1'b0;
            if (cmd == C_IMEM_R) word_ld <= 1'b1;
            state <= (cmd == C_CFG_R || cmd == C_IMEM_R || cmd == C_DMEM_R) ? S_DUMMY : S_DATA;
          end
          S_DUMMY: begin
            state <= S_DATA;
            if (cmd == C_CFG_R)  tx_byte <= cfg_rdata;
            if (cmd == C_DMEM_R) tx_byte <= busy ? 8'h00 : dmem_rdata;
            if (cmd == C_IMEM_R) tx_byte <= word_q[15:8];
            if (cmd[7:1] == 7'b0010000) begin
              tag_prep <= 1'b1; pull_data_ph <= 1'b0;
            end
          end
          S_DATA: begin
            if (cmd == C_CFG_W) begin
              if (addr == 8'h01) begin ctrl_pend <= 1'b1; ctrl_val <= rx_byte; end
              addr <= addr_inc;
            end
            if (cmd == C_CFG_R) begin tx_byte <= cfg_rdata; addr <= addr_inc; end
            if (cmd == C_DMEM_W) addr <= addr_inc;
            if (cmd == C_DMEM_R) begin
              tx_byte <= busy ? 8'h00 : dmem_rdata; addr <= addr_inc;
            end
            if (cmd == C_IMEM_W) begin
              if (!hi_phase) begin hi_byte <= rx_byte; hi_phase <= 1'b1; unit_open <= 1'b1; end
              else begin addr <= addr_inc; hi_phase <= 1'b0; unit_open <= 1'b0; end
            end
            if (cmd == C_IMEM_R) begin
              if (!hi_phase) begin
                tx_byte <= word_q[7:0]; hi_phase <= 1'b1; unit_open <= 1'b1;
                word_ld <= 1'b1;        // next word, sent after this LO
              end else begin
                tx_byte <= word_q[15:8]; addr <= addr_inc; hi_phase <= 1'b0;
                unit_open <= 1'b0;
              end
            end
            if (is_push) begin hold_byte <= rx_byte; hold_valid <= 1'b1; end
            if (cmd[7:1] == 7'b0010000) begin
              if (!pull_data_ph) begin
                tx_byte <= pull_valid ? pull_data : 8'h00;
                pull_data_ph <= 1'b1;
                unit_open <= pull_valid;
              end else begin
                pull_data_ph <= 1'b0; unit_open <= 1'b0; tag_prep <= 1'b1;
              end
            end
          end
          default: ;   // S_IDLE (after NOP), S_IGNORE
        endcase
      end
    end
  end

  assign f_state      = state;
  assign f_cmd        = cmd;
  assign f_unit_open  = unit_open;
  assign f_hold_valid = hold_valid;

endmodule
