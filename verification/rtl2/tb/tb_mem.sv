// Unit testbench for tk2_imem and tk2_dmem (gate 2): IMEM-01, IMEM-05,
// IMEM-06, DMEM-01, DMEM-02, DMEM-04, DMEM-05.
//
// Random host writes, host reads and fetches drive the flip-flop IMEM and the
// latch-array IMEM side by side; both must equal a reference model in every
// cycle (IMEM-06: identical interface and cycle behaviour). The reference is
// the IMEM-01 contract: one synchronous read port, host_re takes it, a write
// in cycle c is read from cycle c+1 on. A reset in the middle must not touch
// the array (IMEM-05, DMEM-05). DMEM: random core/host traffic against a
// reference with combinational read and write at the edge (DMEM-04), 6-bit
// addresses (DMEM-01), one port selected by host_sel (DMEM-02).
// Run: verilator --binary --timing (see test_mem_units.py). Prints PASS.
`timescale 1ns/1ps
module tb_mem;
  import tk2_pkg::*;
  logic clk = 1'b0, rst_n = 1'b0;
  always #5 clk = ~clk;

  logic [6:0]  fetch_addr, host_addr;
  logic        host_re, host_we;
  logic [15:0] host_wdata, rd_ff, rd_lt;
  tk2_imem #(.LATCH(1'b0)) u_ff (.clk, .rst_n, .fetch_addr, .host_re, .host_we, .host_addr,
                                 .host_wdata, .rdata(rd_ff));
  tk2_imem #(.LATCH(1'b1)) u_lt (.clk, .rst_n, .fetch_addr, .host_re, .host_we, .host_addr,
                                 .host_wdata, .rdata(rd_lt));

  logic [5:0] d_core_addr, d_host_addr;
  logic       d_core_we, d_host_sel, d_host_we;
  logic [7:0] d_core_wdata, d_host_wdata, d_rdata;
  tk2_dmem u_dm (.clk, .core_addr(d_core_addr), .core_we(d_core_we), .core_wdata(d_core_wdata),
                 .host_sel(d_host_sel), .host_addr(d_host_addr), .host_we(d_host_we),
                 .host_wdata(d_host_wdata), .rdata(d_rdata));

  logic [15:0] ref_i [128];
  logic [7:0]  ref_d [64];
  logic [15:0] exp_rd;
  int errors = 0, cyc = 0, n_written = 0;
  bit  written [128];

  task automatic drive_random();
    host_we    = ($urandom % 4) == 0;
    host_re    = ($urandom % 5) == 0;
    host_addr  = 7'($urandom);
    host_wdata = 16'($urandom);
    // fetch mostly from written words; sometimes the word written last cycle
    fetch_addr = 7'($urandom);
    d_host_sel = ($urandom % 3) == 0;
    d_core_addr = 6'($urandom); d_host_addr = 6'($urandom);
    d_core_we = $urandom % 2;   d_host_we = $urandom % 2;
    d_core_wdata = 8'($urandom); d_host_wdata = 8'($urandom);
  endtask

  initial begin
    // Load the whole IMEM and DMEM first (IMEM-05: every word written before use).
    host_re = 0; fetch_addr = 0; d_host_sel = 1; d_core_we = 0; d_core_addr = 0;
    d_core_wdata = 0; d_host_wdata = 0; d_host_addr = 0; d_host_we = 0;
    host_we = 0; host_addr = 0; host_wdata = 0;
    repeat (2) @(posedge clk);
    rst_n = 1'b1;
    for (int a = 0; a < 128; a++) begin
      @(negedge clk);
      host_we = 1; host_addr = 7'(a); host_wdata = 16'($urandom); ref_i[a] = host_wdata;
      if (a < 64) begin
        d_host_we = 1; d_host_addr = 6'(a); d_host_wdata = 8'($urandom); ref_d[a] = d_host_wdata;
      end else d_host_we = 0;
    end
    @(negedge clk); host_we = 0; d_host_we = 0;
    @(posedge clk);
    for (cyc = 0; cyc < 20000; cyc++) begin
      @(negedge clk);
      if (cyc == 10000) begin  // reset in the middle: arrays keep their contents
        rst_n = 1'b0; #1 rst_n = 1'b1;
      end
      drive_random();
      #1;
      // DMEM: combinational read of the selected port's address
      if (d_rdata !== ref_d[d_host_sel ? d_host_addr : d_core_addr]) begin
        errors++; $display("DMEM read mismatch cycle %0d", cyc);
      end
      exp_rd = ref_i[host_re ? host_addr : fetch_addr];  // value read at this edge
      @(posedge clk);
      // reference updates at the edge
      if (host_we) ref_i[host_addr] = host_wdata;
      if (d_host_sel ? d_host_we : d_core_we)
        ref_d[d_host_sel ? d_host_addr : d_core_addr] = d_host_sel ? d_host_wdata : d_core_wdata;
      #1;
      if (rd_ff !== exp_rd || rd_lt !== exp_rd) begin
        errors++;
        $display("IMEM mismatch cycle %0d: exp %h ff %h latch %h", cyc, exp_rd, rd_ff, rd_lt);
      end
      if (errors > 10) $fatal(1, "too many errors");
    end
    // write in c, read the same word in c+1 (both variants)
    @(negedge clk); host_we = 1; host_re = 0; host_addr = 7'd5; host_wdata = 16'hBEEF;
    fetch_addr = 7'd9;
    @(negedge clk); host_we = 0; fetch_addr = 7'd5;
    @(posedge clk); #1;
    if (rd_ff !== 16'hBEEF || rd_lt !== 16'hBEEF) begin
      errors++; $display("write-then-read: ff %h latch %h", rd_ff, rd_lt);
    end
    if (errors == 0) $display("PASS"); else $fatal(1, "FAIL %0d", errors);
    $finish;
  end
endmodule
