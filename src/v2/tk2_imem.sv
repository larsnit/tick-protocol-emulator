// Tick v2 instruction memory (requirements 0.2.8 §5).
//
// IMEM_WORDS x 16 bits, one synchronous read port shared by instruction fetch
// and host read (IMEM-01), one write port for the host. No reset of the array
// (IMEM-05); only the read register is reset so that nothing downstream sees
// X before the first fetch. The host side (gate 3) asserts host_re / host_we
// only while no thread is enabled (IMEM-02/03); host_re takes the read port.
//
// LATCH = 0: flip-flop array. LATCH = 1: latch array behind the same
// interface (IMEM-06, open question G2-Q2): the write is staged in flops and
// the addressed row is transparent while clk is low in the following cycle,
// so a read at the end of that cycle returns the new word, exactly as the
// flip-flop array does. The latch variant is the only place in the design
// where clk reaches a data path (SYS-02 exception).
import tk2_pkg::*;

module tk2_imem #(
  parameter bit LATCH = 1'b0
) (
  input  logic        clk,
  input  logic        rst_n,
  input  logic [6:0]  fetch_addr,
  input  logic        host_re,
  input  logic        host_we,
  input  logic [6:0]  host_addr,
  input  logic [15:0] host_wdata,
  output logic [15:0] rdata
);

  logic [15:0] mem [tk2_pkg::IMEM_WORDS] /* verilator public_flat_rw */;
  logic [6:0]  raddr;

  assign raddr = host_re ? host_addr : fetch_addr;

  generate if (LATCH) begin : g_latch
    logic        we_q;
    logic [6:0]  wa_q;
    logic [15:0] wd_q;
    always_ff @(posedge clk or negedge rst_n) begin
      if (!rst_n) begin we_q <= 1'b0; wa_q <= '0; wd_q <= '0; end
      else begin we_q <= host_we; wa_q <= host_addr; wd_q <= host_wdata; end
    end
    for (genvar i = 0; i < tk2_pkg::IMEM_WORDS; i++) begin : g_row
      logic en;
      assign en = we_q && wa_q == 7'(i) && !clk;
      always_latch if (en) mem[i] = wd_q;
    end
  end else begin : g_ff
    always_ff @(posedge clk) begin
      if (host_we) mem[host_addr] <= host_wdata;
    end
  end endgenerate

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) rdata <= '0;
    else        rdata <= mem[raddr];
  end

endmodule
