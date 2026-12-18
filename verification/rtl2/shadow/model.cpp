// C ABI around the Verilator model of shadow_top, loaded from Python (ctypes).
// One handle = one independent RTL instance (one per ISS Chip).
#include <cstdint>
#include <cstring>
#include "Vshadow_top.h"
#include "verilated.h"
#ifdef SHADOW_MEM
#include "Vshadow_top___024root.h"
#endif

namespace {
struct Inst {
  VerilatedContext ctx;
  Vshadow_top* top;
  // Harness self-test: flip out_bus bit `bad_bit` in every read from cycle
  // `bad_cycle` on (-1 = off). Never used by a real comparison.
  int bad_bit = -1;
  long bad_cycle = -1;
  long cycle = 0;
  // Verilator keeps a per-thread "current context" pointer that scope
  // registration and teardown use (VerilatedScope ctor/dtor). With several
  // instances in one process it must point at this instance's context
  // whenever a model is built or destroyed, or it may name a context that
  // was already freed.
  Inst() {
    Verilated::threadContextp(&ctx);
    top = new Vshadow_top(&ctx);
  }
  ~Inst() {
    Verilated::threadContextp(&ctx);
    top->final();
    delete top;
    top = nullptr;
  }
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
#ifdef SHADOW_MEM
// Gate 2: backdoor access to the IMEM / DMEM arrays (the host link that
// writes them is gate 3). Settles combinational logic after a write.
#define IMEM_ARR(p) (p)->top->rootp->shadow_top__DOT__u_dut__DOT__u_imem__DOT__mem
#define DMEM_ARR(p) (p)->top->rootp->shadow_top__DOT__u_dut__DOT__u_dmem__DOT__mem
void tk2_imem_write(void* h, int addr, int v) {
  Inst* p = static_cast<Inst*>(h);
  IMEM_ARR(p)[addr & 127] = uint16_t(v);
  p->top->eval();
}
int tk2_imem_read(void* h, int addr) {
  return IMEM_ARR(static_cast<Inst*>(h))[addr & 127];
}
void tk2_dmem_write(void* h, int addr, int v) {
  Inst* p = static_cast<Inst*>(h);
  DMEM_ARR(p)[addr & 63] = uint8_t(v);
  p->top->eval();
}
void tk2_dmem_read_all(void* h, uint8_t* dst) {
  Inst* p = static_cast<Inst*>(h);
  for (int i = 0; i < 64; i++) dst[i] = DMEM_ARR(p)[i];
}
#endif
void tk2_clock(void* h) {
  Inst* p = static_cast<Inst*>(h);
  p->top->clk = 1;
  p->top->eval();
  p->top->clk = 0;
  p->top->eval();
  p->cycle++;
}
}
