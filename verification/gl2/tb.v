`default_nettype none
`timescale 1ns / 1ps

/* Testbench for the v2 chip at its Tiny Tapeout pins. test_gl.py drives the
   SPI host link on ui_in[2:0] and the pads on uio_in, and reads uo_out and
   uio_out. With GL_TEST it runs the post-route netlist. */
module tb ();

`ifndef SDF_FILE
  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end
`else
  // timing-annotated gate-level run (Makefile SDF=...); no waveform dump
  initial $sdf_annotate(`SDF_FILE, user_project);
`endif

  reg clk;
  reg rst_n;
  reg ena;
  reg [7:0] ui_in;
  reg [7:0] uio_in;
  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;
`ifdef GL_TEST
  wire VPWR = 1'b1;
  wire VGND = 1'b0;
`endif

  tt_um_larsnitschke_tick user_project (
`ifdef GL_TEST
      .VPWR   (VPWR),
      .VGND   (VGND),
`endif
      .ui_in  (ui_in),
      .uo_out (uo_out),
      .uio_in (uio_in),
      .uio_out(uio_out),
      .uio_oe (uio_oe),
      .ena    (ena),
      .clk    (clk),
      .rst_n  (rst_n)
  );

endmodule
