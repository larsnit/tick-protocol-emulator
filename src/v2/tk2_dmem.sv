// Tick v2 data memory (requirements 0.2.8 §6).
//
// DMEM_BYTES x 8 bits, one port (DMEM-02): combinational read, write at the
// clock edge, so a store in cycle c is seen by any load from cycle c+1 on
// (CORE-10, DMEM-04). Addresses wrap modulo the size (DMEM-01, 6-bit
// address). No reset (DMEM-05). The host (gate 3, decision D3) uses the port
// only while no thread is enabled: host_sel then owns it.
import tk2_pkg::*;

module tk2_dmem (
  input  logic       clk,
  input  logic [5:0] core_addr,
  input  logic       core_we,
  input  logic [7:0] core_wdata,
  input  logic       host_sel,
  input  logic [5:0] host_addr,
  input  logic       host_we,
  input  logic [7:0] host_wdata,
  output logic [7:0] rdata
);

  logic [7:0] mem [tk2_pkg::DMEM_BYTES] /* verilator public_flat_rw */;
  logic [5:0] addr;
  logic       we;
  logic [7:0] wdata;

  assign addr  = host_sel ? host_addr : core_addr;
  assign we    = host_sel ? host_we : core_we;
  assign wdata = host_sel ? host_wdata : core_wdata;
  assign rdata = mem[addr];

  always_ff @(posedge clk) begin
    if (we) mem[addr] <= wdata;
  end

endmodule
