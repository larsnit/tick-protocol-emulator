// C ABI around the Verilator model of shadow_top, loaded from Python (ctypes).
// One handle = one independent RTL instance (one per ISS Chip).
#include <cstdint>
#include <cstring>
#include "Vshadow_top.h"
#include "verilated.h"

namespace {
struct Inst {
  VerilatedContext ctx;
  Vshadow_top* top;
  // Harness self-test: flip out_bus bit `bad_bit` in every read from cycle
  // `bad_cycle` on (-1 = off). Never used by a real comparison.
  int bad_bit = -1;
  long bad_cycle = -1;
  long cycle = 0;
  Inst() { top = new Vshadow_top(&ctx); }
  ~Inst() { top->final(); delete top; }
};

template <typename W>
void put(W& wide, const uint8_t* src, int nbits) {
  const int words = (nbits + 31) / 32;
  for (int i = 0; i < words; i++) {
    uint32_t v = 0;
    for (int b = 0; b < 4; b++) {
      int idx = i * 4 + b;
      if (idx * 8 < nbits) v |= uint32_t(src[idx]) << (8 * b);
    }
    wide[i] = v;
  }
}

template <typename W>
void get(const W& wide, uint8_t* dst, int nbits) {
  const int bytes = (nbits + 7) / 8;
  for (int idx = 0; idx < bytes; idx++) dst[idx] = (wide[idx / 4] >> (8 * (idx % 4))) & 0xFF;
}
}  // namespace

extern "C" {
void* tk2_new() {
  Inst* p = new Inst();
  p->top->clk = 0;
  p->top->rst_n = 1;
  p->top->eval();
  p->top->rst_n = 0;   // negedge: asynchronous reset
  p->top->eval();
  p->top->rst_n = 1;
  p->top->eval();
  return p;
}
void tk2_free(void* h) { delete static_cast<Inst*>(h); }
int tk2_in_bits() { return SHADOW_IN_W; }
int tk2_out_bits() { return SHADOW_OUT_W; }
// Apply inputs and settle combinational logic (no clock edge).
void tk2_set(void* h, const uint8_t* in) {
  Inst* p = static_cast<Inst*>(h);
  put(p->top->in_bus, in, SHADOW_IN_W);
  p->top->eval();
}
void tk2_get(void* h, uint8_t* out) {
  Inst* p = static_cast<Inst*>(h);
  get(p->top->out_bus, out, SHADOW_OUT_W);
  if (p->bad_bit >= 0 && p->cycle >= p->bad_cycle) out[p->bad_bit / 8] ^= uint8_t(1u << (p->bad_bit % 8));
}
void tk2_corrupt(void* h, int bit, long cycle) {
  Inst* p = static_cast<Inst*>(h);
  p->bad_bit = bit;
  p->bad_cycle = cycle;
}
// One rising edge with the inputs last applied, then clock low again.
void tk2_clock(void* h) {
  Inst* p = static_cast<Inst*>(h);
  p->top->clk = 1;
  p->top->eval();
  p->top->clk = 0;
  p->top->eval();
  p->cycle++;
}
}
