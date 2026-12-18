// Tick v2 host link, byte layer (requirements 0.2.8 HL-01, HL-04; docs/isa.md
// "Host link (4-pin SPI)").
//
// SPI mode 0, MSB first, one clock domain: SCLK, MOSI and CS_n pass through
// 2-flop synchronisers and edge detectors. This layer knows nothing about
// commands. It gives the command layer
//   - cs_fall / cs_rise: transaction start and end (one-cycle strobes);
//   - byte_done + rx_byte: a complete byte, in the cycle its 8th SCLK rise is
//     seen (rx_byte is valid only in that cycle);
// and takes
//   - status: the STATUS byte, loaded on cs_fall and sent as the first byte;
//   - tx_byte: the next byte to send, loaded on the SCLK fall that follows
//     byte_done (mode 0: the chip changes MISO after the falling edge).
//
// Timing contract with the command layer: at SCLK <= f_clk/8 a fall is seen
// at least 3 cycles after the rise that gave byte_done, so tx_byte must be
// valid by the second cycle after byte_done. A partial byte at CS_n rise is
// discarded (bit_cnt restarts at the next CS_n fall).
module tk2_hl_byte (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       sclk_i,
  input  logic       mosi_i,
  input  logic       cs_n_i,
  output logic       miso,
  output logic       cs_fall,
  output logic       cs_rise,
  output logic       active,     // CS_n low (synchronised) and not an edge cycle
  output logic       byte_done,
  output logic [7:0] rx_byte,
  input  logic [7:0] status,
  input  logic [7:0] tx_byte,
  output logic [2:0] bit_cnt     // observation (formal)
);
  logic [1:0] sclk_s, mosi_s, cs_s;
  logic       sclk_d, cs_d;
  logic       sclk_rise, sclk_fall;
  logic [6:0] rx_sr;
  logic [6:0] tx_sr;             // bits still to send after the one on MISO

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      sclk_s <= 2'b00; mosi_s <= 2'b00; cs_s <= 2'b11;
      sclk_d <= 1'b0;  cs_d <= 1'b1;
    end else begin
      sclk_s <= {sclk_s[0], sclk_i};
      mosi_s <= {mosi_s[0], mosi_i};
      cs_s   <= {cs_s[0], cs_n_i};
      sclk_d <= sclk_s[1];
      cs_d   <= cs_s[1];
    end
  end

  assign sclk_rise = sclk_s[1] && !sclk_d;
  assign sclk_fall = !sclk_s[1] && sclk_d;
  assign cs_fall   = !cs_s[1] && cs_d;
  assign cs_rise   = cs_s[1] && !cs_d;
  assign active    = !cs_s[1] && !cs_d;
  assign byte_done = active && sclk_rise && bit_cnt == 3'd7;
  assign rx_byte   = {rx_sr, mosi_s[1]};

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      bit_cnt <= 3'd0; rx_sr <= '0; tx_sr <= '0; miso <= 1'b0;
    end else if (cs_fall) begin
      bit_cnt <= 3'd0;
      miso    <= status[7];
      tx_sr   <= status[6:0];
    end else if (cs_rise) begin
      bit_cnt <= 3'd0;
      miso    <= 1'b0;
    end else if (active) begin
      if (sclk_rise) begin
        rx_sr   <= rx_byte[6:0];
        bit_cnt <= bit_cnt + 3'd1;
      end
      if (sclk_fall) begin
        if (bit_cnt == 3'd0) begin     // first fall of a new byte
          miso  <= tx_byte[7];
          tx_sr <= tx_byte[6:0];
        end else begin
          miso  <= tx_sr[6];
          tx_sr <= {tx_sr[5:0], 1'b0};
        end
      end
    end
  end

endmodule
