/*
 * Copyright (c) 2026 Lars Nitschke
 * SPDX-License-Identifier: Apache-2.0
 *
 * Tiny Tapeout top of Tick v2: the full chip (tk2_chip).
 *
 *   ui[0] SCLK   ui[1] MOSI   ui[2] CS_n   ui[3..7] reserved (tie low)
 *   uo[0] MISO   uo[1] IRQ    uo[2] RUN    uo[3] ERR
 *   uo[4] MISS0  uo[5] TICK0  uo[6] MISS1  uo[7] TICK1
 *   uio[7:0] protocol pins
 */
module tt_um_larsnitschke_tick (
  input  logic [7:0] ui_in,
  output logic [7:0] uo_out,
  input  logic [7:0] uio_in,
  output logic [7:0] uio_out,
  output logic [7:0] uio_oe,
  input  logic       ena,
  input  logic       clk,
  input  logic       rst_n
);
  tk2_chip u_chip (.ui_in, .uo_out, .uio_in, .uio_out, .uio_oe, .ena, .clk, .rst_n);
endmodule
