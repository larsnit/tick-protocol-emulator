// The core's promises at one lane's request port (LANE-04), written once.
//
// Gate 1 instantiates this with AS_ASSERT = 0: the lane is proved under these
// assumptions. Gate 2 instantiates it on the core's outputs with AS_ASSERT = 1:
// the core must guarantee them (VER-02 assume-guarantee). Each rule names the
// requirement or ISS behaviour it comes from; every assumption has a cover in
// the lane proof (VER-03).
//
// Inputs are the values at the lane boundary in the acceptance cycle (the
// request is in the lane's input register path in that cycle, CON-02), plus
// the lane's registered outputs.
import tk2_pkg::*;

module lane_assume #(
  parameter bit AS_ASSERT = 1'b0
) (
  input logic                clk,
  input logic                rst_n,
  input tk2_pkg::lane_req_t  req,
  input logic                enable_r,
  input logic [1:0]          credit,     // lane output (registered)
  input logic                wake,       // lane output (registered)
  input logic                trap_req    // lane output (registered)
);
  // Waiting: from the acceptance of an IN.T or a WAIT until the lane's wake
  // has been visible to the thread (CORE-07, CON-07). A trap ends it too.
  logic waiting;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) waiting <= 1'b0;
    else if (!enable_r || trap_req) waiting <= 1'b0;
    else if (req.valid && (req.kind == RK_IN || req.kind == RK_WAIT)) waiting <= 1'b1;
    else if (wake) waiting <= 1'b0;

  logic       p_valid, p_enable;
  logic [1:0] p_credit;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin p_valid <= 1'b0; p_enable <= 1'b0; p_credit <= 2'd3; end
    else begin p_valid <= req.valid; p_enable <= enable_r; p_credit <= credit; end

  logic r_slot, r_credit, r_wait, r_enable, r_legal;
  always_comb begin
    // A1 (CON-01): a thread issues at most every other cycle (strict alternation).
    r_slot = !(req.valid && p_valid);
    // A2 (CORE-05/06): a timed request only with credit >= 1 as the core saw it
    // in X, i.e. the lane's credit output of the previous cycle.
    r_credit = !(req.valid && req.timed && p_credit == 2'd0);
    // A3 (CORE-07): a waiting thread issues nothing.
    r_wait = !(req.valid && waiting);
    // A4: a disabled thread issues nothing.
    r_enable = !(req.valid && !p_enable);
    // A5 (ISA-03, §4a): only legal encodings reach the lane.
    r_legal = 1'b1;
    if (req.valid) begin
      if (req.kind == RK_WAITQ) r_legal &= req.timed && !req.wait_mask[4];
      if (req.kind == RK_WAIT && req.wait_mask[4])
        r_legal &= req.timed && (req.wait_tc == 2'd0 || req.wait_tc == 2'd2);
      if (req.kind == RK_WAIT && !req.wait_mask[4]) r_legal &= !req.timed;
      if (req.kind == RK_XFER)
        r_legal &= req.timed && req.n >= 5'd1 && req.n <= 5'd16 && req.mode != 2'd3
                   && (req.mode == 2'd1 || req.n <= 5'd8);
      if (req.kind == RK_IN) r_legal &= req.timed;
      if (req.kind == RK_EVCLR || req.kind == RK_RX_TAKE || req.kind == RK_ERR_CLR)
        r_legal &= !req.timed;
    end
  end

  generate if (AS_ASSERT) begin : g_assert
    always_comb if (rst_n) begin
      assert (r_slot); assert (r_credit); assert (r_wait); assert (r_enable); assert (r_legal);
    end
  end else begin : g_assume
    always_comb if (rst_n) begin
      assume (r_slot); assume (r_credit); assume (r_wait); assume (r_enable); assume (r_legal);
    end
    // VER-03: each assumption leaves the interesting case reachable.
    always_comb if (rst_n) begin
      cover (req.valid && req.timed && credit == 2'd1);
      cover (req.valid && req.kind == RK_WAIT && wake);
      cover (waiting && wake);
      cover (req.valid && req.kind == RK_XFER && req.n == 5'd16 && req.mode == 2'd1);
    end
  end endgenerate
endmodule
