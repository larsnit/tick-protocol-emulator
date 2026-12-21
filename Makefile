# Tick v2 — top-level build / verification targets
# The v1 core (tick_v1_top) was removed from the repository; keep a local copy
# in ./v1/ (gitignored) if you need it.
REPO := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
export PYTHONPATH := $(REPO)/sw:$(REPO)/verification:$(PYTHONPATH)
# Prefer project venv when present (CI / local).
PYTHON ?= $(shell if [ -x "$(REPO)/.venv/bin/python" ]; then echo "$(REPO)/.venv/bin/python"; else echo python3; fi)

.PHONY: help test test-model test-gl test-pins clean

help:
	@echo "Targets:"
	@echo "  make test          lint-v2 + ISS pytest + harness self-tests + RTL pin tests"
	@echo "  make test-model    pytest verification/model2 (golden ISS)"
	@echo "  make test-gl       v2 gate-level tests at the pins (needs PDK_ROOT, netlist)"
	@echo "                     SDF=<file> CLK_NS=<ns> for a timing-annotated run"
	@echo "  make test-pins     the same pin-level tests on the v2 RTL"
	@echo "  make lint-v2       verilator -Wall + yosys (slang) check -assert"
	@echo "  make test-rtl2     harness self-tests (verification/rtl2)"
	@echo "  make test-perf     gate 5: PERF-02..13 at the pads of the v2 RTL chip (~15 min)"
	@echo "  make test-shadow   model2 suite with the RTL SoC as a lockstep shadow"
	@echo "  make formal-v2     SymbiYosys proofs and covers (verification/formal2)"
	@echo "  make mutate-v2     formal mutation check"
	@echo "  make mutate-chip   host-link mutants against the full-chip bench (~10 min)"
	@echo "  make synth-v2      Yosys synthesis + STA summary"
	@echo "  make test-v2       everything above except test-gl"
	@echo "  make clean         remove sim / formal / synth build products"

test: lint-v2 test-model test-rtl2 test-pins

test-model:
	cd $(REPO) && $(PYTHON) -m pytest verification/model2 -q

# VER-07: the v2 chip at its pins, post-route netlist (copy
# runs/<tag>/final/nl/tt_um_larsnitschke_tick.nl.v (no power pins) to
# verification/gl2/gate_level_netlist.v first, as the GDS action does).
test-gl:
	@test -n "$(PDK_ROOT)" || (echo "PDK_ROOT not set"; exit 1)
	cd $(REPO)/verification/gl2 && $(MAKE) GATES=yes

# The same pin-level tests on the RTL.
test-pins:
	cd $(REPO)/verification/gl2 && $(MAKE)

clean:
	cd $(REPO)/verification/gl2 && $(MAKE) clean || true
	rm -rf $(REPO)/verification/gl2/sim_build $(REPO)/verification/rtl2/shadow/build
	rm -rf $(REPO)/verification/formal2/*_bmc $(REPO)/verification/formal2/*_cover $(REPO)/verification/formal2/*_prove
	rm -rf $(REPO)/synth
	find $(REPO) -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find $(REPO) -type d -name .pytest_cache -exec rm -rf {} + 2>/dev/null || true

# ---------------------------------------------------------------------------
# Tick v2, gates 1-3 (src/v2): lint, shadow lockstep, formal, synthesis + STA
# Needs Yosys with the slang plugin (OSS CAD Suite 2026-12-01 or later): the
# built-in read_verilog -sv mis-inlines nested tasks in tk2_lane.
# ---------------------------------------------------------------------------
V2_PKG  := $(REPO)/src/v2/tk2_pkg.sv
V2_SRC  := $(V2_PKG) $(filter-out $(V2_PKG),$(sort $(wildcard $(REPO)/src/v2/*.sv)))
V2_TOPS := $(basename $(notdir $(filter-out $(V2_PKG),$(V2_SRC))))
V2_LINT := -Wall -Wno-DECLFILENAME -Wno-IMPORTSTAR -Wno-UNUSEDPARAM

.PHONY: lint-v2 test-rtl2 test-perf test-shadow formal-v2 mutate-v2 mutate-chip synth-v2 test-v2

lint-v2:
	@for t in $(V2_TOPS); do echo "=== verilator lint $$t"; \
		verilator --lint-only $(V2_LINT) --top-module $$t $(V2_SRC) || exit 1; done
	@for t in tk2_lanes tk2_cluster tk2_chip; do echo "=== yosys (slang frontend) check -assert ($$t)"; \
		yosys -m slang -q -p "read_slang $(V2_SRC) --top $$t; hierarchy -check -top $$t; proc; check -assert" || exit 1; done

# Harness self-tests (VER-04).
test-rtl2:
	cd $(REPO) && $(PYTHON) -m pytest verification/rtl2 -q

# Gate 5: PERF-02..13 at the pads of the full RTL chip, host bytes over SPI
test-perf:
	cd $(REPO) && $(PYTHON) -m pytest verification/perf2 -q

# Every gate-0 model test with the RTL SoC (cluster, configuration storage, FIFOs)
# as a shadow (summary at the end). g3 compares everything g2 does, and more.
test-shadow:
	cd $(REPO) && TICK_SHADOW=g3 $(PYTHON) -m pytest -p rtl2.shadow.plugin verification/model2 -q

formal-v2:
	cd $(REPO)/verification/formal2 && sby -f tk2_timer.sby bmc && sby -f tk2_pins.sby prove && \
		sby -f tk2_lane.sby bmc && sby -f tk2_lane.sby cover && \
		sby -f tk2_core.sby prove && sby -f tk2_core.sby cover && \
		sby -f tk2_hl.sby prove && sby -f tk2_hl.sby cover && \
		sby -f tk2_soc.sby prove && sby -f tk2_soc.sby cover && \
		sby -f tk2_fifo.sby prove && sby -f tk2_fifo.sby cover

mutate-v2:
	cd $(REPO) && $(PYTHON) verification/formal2/mutate.py

# Gate 3: host-link command-layer mutants against the full-chip bench (~10 min).
mutate-chip:
	cd $(REPO) && $(PYTHON) verification/rtl2/mutate_chip.py

synth-v2:
	cd $(REPO) && $(PYTHON) scripts/v2/synth_sta.py

test-v2: lint-v2 test-rtl2 test-perf test-shadow formal-v2 mutate-v2 mutate-chip synth-v2
