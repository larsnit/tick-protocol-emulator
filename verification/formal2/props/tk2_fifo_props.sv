// Formal properties of the host FIFO (gate 3): FIFO-01 (all DEPTH entries
// usable, first in first out), FIFO-02 (a same-cycle push and pop when full
// keeps occupancy and drops nothing), FIFO-03 (registered status consistent),
// FIFO-04 (clear empties it). Inputs free in every cycle.
module tk2_fifo_ftop (
  input logic       clk,
  input logic       rst_n,
  input logic       clear,
  input logic       push,
  input logic [9:0] wdata,
  input logic       pop,
  input logic       f_mark     // marks the one push whose data is tracked
);
  logic [9:0]  head;
  logic [3:0]  count;
  logic        empty, full, drop;
  logic [79:0] f_mem;
  logic [2:0]  f_rd;

  tk2_fifo #(.W(10), .DEPTH(8)) dut (.*);

  logic past_ok = 1'b0;
  always_ff @(posedge clk) past_ok <= 1'b1;
  always_comb assume (rst_n == past_ok);

  logic       pop_eff, push_eff;
  assign pop_eff  = pop && count != 0;
  assign push_eff = push && !drop;

  // Tracked entry: data of the marked push and its distance from the head.
  logic       trk;
  logic [3:0] tdist;
  logic [9:0] trk_data;
  logic       p_ok, p_full_pp, p_clear;
  logic [3:0] p_count;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      trk <= 1'b0; tdist <= '0; trk_data <= '0; p_ok <= 1'b0; p_full_pp <= 1'b0;
      p_clear <= 1'b0; p_count <= '0;
    end else begin
      p_ok      <= 1'b1;
      p_full_pp <= full && push && pop && !clear;
      p_clear   <= clear;
      p_count   <= count;
      if (clear) trk <= 1'b0;
      else if (trk) begin
        if (pop_eff) begin
          if (tdist == 0) trk <= 1'b0;
          else tdist <= tdist - 4'd1;
        end
      end else if (push_eff && f_mark) begin
        trk <= 1'b1; trk_data <= wdata; tdist <= count - 4'(pop_eff);
      end
    end
  end

  always_comb if (rst_n) begin
    // FIFO-03
    assert (count <= 4'd8);
    assert (empty == (count == 0) && full == (count == 8));
    // FIFO-01: a push is dropped only when full and nothing is popped
    if (push && !clear) assert (drop == (count == 8 && !pop));
    // FIFO-01: first in, first out; every entry intact
    if (trk) assert (tdist < count);
    if (trk && tdist == 0) assert (head == trk_data);
  end
  always_comb if (rst_n && p_ok) begin
    if (p_full_pp) assert (count == 4'd8);     // FIFO-02
    if (p_clear) assert (count == 0);          // FIFO-04
  end

  always_comb if (rst_n) begin
    cover (trk && tdist == 7 && count == 8);
    cover (trk && tdist == 0 && pop_eff && p_full_pp);
  end

  logic _unused;
  assign _unused = &{1'b0, f_mem, f_rd, p_count};
endmodule
