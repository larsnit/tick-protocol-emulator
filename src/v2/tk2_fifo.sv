// Tick v2 host FIFO (requirements 0.2.8 §10, FIFO-01..04).
//
// FIFO_DEPTH entries of W bits, all usable (FIFO-01). One writer and one
// reader per cycle; in the ISS the core side of a FIFO acts in the cycle of
// its X (FIFO-02 exception), the host side in the cycle of its operation.
// A pop of an empty FIFO does nothing. A push when the FIFO is full is
// dropped and reported on `drop`, unless the same cycle pops: then the pop
// makes room and occupancy is kept (FIFO-02). Count, empty and full are
// registers (FIFO-03). `clear` (soft reset, FIFO-04) empties the FIFO.
module tk2_fifo #(
  parameter int W = 10,
  parameter int DEPTH = 8
) (
  input  logic         clk,
  input  logic         rst_n,
  input  logic         clear,
  input  logic         push,
  input  logic [W-1:0] wdata,
  input  logic         pop,
  output logic [W-1:0] head,
  output logic [3:0]   count /* verilator public_flat_rw */,
  output logic         empty /* verilator public_flat_rw */,
  output logic         full /* verilator public_flat_rw */,
  output logic         drop,
  // observation (VER-04: FIFO contents every cycle)
  output logic [DEPTH*W-1:0] f_mem,
  output logic [2:0]   f_rd
);
  logic [W-1:0] mem [DEPTH] /* verilator public_flat_rw */;
  logic [2:0]   rd /* verilator public_flat_rw */, wr;
  logic         pop_eff, push_eff;
  logic [3:0]   n_count;

  assign pop_eff  = pop && count != 4'd0;
  assign push_eff = push && (count - 4'(pop_eff)) < 4'(DEPTH);
  assign drop     = push && !push_eff;
  assign n_count  = clear ? 4'd0 : count - 4'(pop_eff) + 4'(push_eff);
  assign head     = mem[rd];
  assign wr       = rd + count[2:0];

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      rd <= '0; count <= '0; empty <= 1'b1; full <= 1'b0;
    end else begin
      rd    <= clear ? 3'd0 : rd + 3'(pop_eff);
      count <= n_count;
      empty <= n_count == 4'd0;
      full  <= n_count == 4'(DEPTH);
    end
  end

  // Entries need no reset: only entries below `count` are ever read.
  always_ff @(posedge clk) begin
    if (push_eff && !clear) mem[wr] <= wdata;
  end

  always_comb for (int i = 0; i < DEPTH; i++) f_mem[i*W +: W] = mem[i];
  assign f_rd = rd;

endmodule
