// Tick v2 lane subsystem: shared types and constants (gate 1, G1-0).
// Requirements 0.2.8: §2 constants, LANE-04 interface, §9a thread block.
// The request layout matches verification/rtl2/shadow/layout.py REQ_FIELDS
// (LSB first); a test checks the two stay equal.
package tk2_pkg;

  localparam int N_THREADS     = 2;      // §2
  localparam int N_LP          = 4;      // LP_PER_THREAD
  localparam int N_PHYS        = 8;      // uio pins
  localparam int N_EV          = 4;      // §2
  localparam int QUEUE_CAP     = 3;      // Q-01: input register + active + pending
  localparam int PER_W         = 20;     // TMR-01: 20.4 fixed point (16.4 used + 4 int bits)
  localparam int PER_MIN       = 16;     // TMR-01: PER < 1.0 behaves as 1.0
  localparam int ACCUM_STEP    = 16;     // one cycle in 20.4 fixed point
  localparam int TIME_W        = 16;     // D8
  localparam int CFG_BYTES     = 32;     // §9a thread block 0x00..0x1F

  // LaneReq.kind (layout.py REQ_KINDS)
  typedef enum logic [2:0] {
    RK_SET     = 3'd0,
    RK_XFER    = 3'd1,
    RK_IN      = 3'd2,
    RK_WAIT    = 3'd3,
    RK_WAITQ   = 3'd4,
    RK_EVCLR   = 3'd5,
    RK_RX_TAKE = 3'd6,
    RK_ERR_CLR = 3'd7
  } req_kind_e;

  // Packed MSB first, so the LSB-first field order of layout.py is reversed.
  typedef struct packed {
    logic [7:0] data;
    logic [4:0] n;          // XFER bit count 1..16
    logic [1:0] mode;       // XferMode: 0 out, 1 in, 2 both
    logic [1:0] wait_tc;    // WaitTc: 0 none, 1 rearm, 2 stop, 3 idle
    logic [4:0] wait_mask;  // EV0..3 + TICK (bit 4)
    logic [1:0] lp;
    logic       oe;
    logic [3:0] val;
    logic [7:0] mask;
    logic       timed;
    req_kind_e  kind;
    logic       valid;
  } lane_req_t;

  localparam int REQ_W = 42;  // $bits(lane_req_t); checked in tk2_lanes

  // Pin modes (PinMode)
  localparam logic [1:0] PM_INPUT     = 2'd0;
  localparam logic [1:0] PM_PUSHPULL  = 2'd1;
  localparam logic [1:0] PM_OPENDRAIN = 2'd2;

  // MISS policies (MissPolicy)
  localparam logic [1:0] MP_FLAG    = 2'd0;
  localparam logic [1:0] MP_TRAP    = 2'd1;
  localparam logic [1:0] MP_DEFAULT = 2'd2;
  localparam logic [1:0] MP_STRETCH = 2'd3;

  // Thread-block byte offsets (CFG §9a)
  localparam int OFF_PINMAP_LO = 'h00;
  localparam int OFF_PINMAP_HI = 'h01;
  localparam int OFF_PINMODE   = 'h02;
  localparam int OFF_PINIDLE   = 'h03;
  localparam int OFF_ENGINE    = 'h04;
  localparam int OFF_CLKCFG    = 'h05;
  localparam int OFF_TICK      = 'h06;
  localparam int OFF_MISS      = 'h07;
  localparam int OFF_DEFAULT   = 'h08;
  localparam int OFF_PER_L     = 'h09;
  localparam int OFF_PER_M     = 'h0A;
  localparam int OFF_PER_H     = 'h0B;
  localparam int OFF_PHASE_L   = 'h0C;
  localparam int OFF_PHASE_H   = 'h0D;
  localparam int OFF_START_PC  = 'h0E;
  localparam int OFF_MISS_VEC  = 'h0F;
  localparam int OFF_EV0_CFG   = 'h10;  // + 2*i
  localparam int OFF_EV0_TRAP  = 'h11;  // + 2*i
  localparam int OFF_GLITCH    = 'h18;
  localparam int OFF_EV_LATCH  = 'h19;
  localparam int OFF_SMP_DLY   = 'h1A;
  localparam int OFF_DRV_DLY   = 'h1B;
  localparam int OFF_OE_GATE   = 'h1C;
  localparam int OFF_ARB_TRAP  = 'h1D;

  // Lane -> core outputs (LANE-04), all registered.
  typedef struct packed {
    logic [3:0]  ev_pending;
    logic        tick;
    logic [15:0] time_v;
    logic        trap_ev;
    logic [6:0]  trap_vec;
    logic        trap_req;
    logic        arb;
    logic        overrun;
    logic        miss;
    logic [15:0] result;
    logic        result_valid;
    logic        int_bit;
    logic [4:0]  evf;
    logic        wake;
    logic [1:0]  credit;
  } lane_out_t;

  // ------------------------------------------------------------------------
  // Core (gate 2, §4 CORE-01)
  // ------------------------------------------------------------------------
  localparam int IMEM_WORDS = 128;  // §2
  localparam int DMEM_BYTES = 64;   // §2
  localparam logic [7:0] ID_V2 = 8'h39;

  // Wait reasons (ISS ThreadState.wait_reason)
  localparam logic [2:0] WR_NONE      = 3'd0;
  localparam logic [2:0] WR_FIFO_PULL = 3'd1;
  localparam logic [2:0] WR_FIFO_PUSH = 3'd2;
  localparam logic [2:0] WR_MFS_RX    = 3'd3;
  localparam logic [2:0] WR_LANE      = 3'd4;

  // Per-thread architectural state (CORE-01) plus the sticky error bits the
  // core owns (UNDER, MAP, CFG, ILL) and the TIME_H latch (TMR-08).
  typedef struct packed {
    logic [7:0]      time_latch;
    logic            ill;
    logic            cfg_err;
    logic            map_err;
    logic            under;
    logic            lane_in;    // lane wait is for IN.T (else WAIT)
    logic [2:0]      wreason;    // WR_*; WR_NONE = not waiting
    logic [4:0]      evf;
    logic            cmd;
    logic            last;
    logic            c;
    logic            z;
    logic [3:0][7:0] regs;
    logic [6:0]      pc;
  } thread_st_t;

endpackage
