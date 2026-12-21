# Tick — top-level build / verification targets
REPO := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
# checkers: verification/checkers. Never put verification/model on this path for
# cocotb — same feature basenames as verification/rtl/test_*.py.
export PYTHONPATH := $(REPO)/sw:$(REPO)/verification:$(REPO)/verification/rtl:$(REPO)/verification/rtl/lib:$(PYTHONPATH)
# Prefer project venv when present (CI / local).
PYTHON ?= $(shell if [ -x "$(REPO)/.venv/bin/python" ]; then echo "$(REPO)/.venv/bin/python"; else echo python3; fi)

# Must match info.yaml project.source_files (order preserved).
SRC_SV := \
	$(REPO)/src/host_fifo.sv \
	$(REPO)/src/tick_imem.sv \
	$(REPO)/src/tick_cfg.sv \
	$(REPO)/src/tick_timer.sv \
	$(REPO)/src/tick_events.sv \
	$(REPO)/src/tick_queue.sv \
	$(REPO)/src/tick_issue.sv \
	$(REPO)/src/tick_core.sv \
	$(REPO)/src/host_spi.sv \
	$(REPO)/src/tick_v1_top.sv

.PHONY: help test test-full test-model test-rtl test-gl test-pins formal synth lint clean fuzz-seeds harden-sta sta-report

help:
	@echo "Targets:"
	@echo "  make test          lint + ISS pytest + cocotb RTL (~30 s)"
	@echo "  make test-full     test + formal + 1000×500 fuzz on three seeds"
	@echo "  make lint          Yosys check -assert + verilator -Wall (pre-flatten)"
	@echo "  make test-model    pytest verification/model"
	@echo "  make test-rtl      cocotb RTL (verification/rtl; auto-discovers test_*.py)"
	@echo "  make test-gl       v2 gate-level tests at the pins (needs PDK_ROOT, netlist)"
	@echo "  make test-pins     the same pin-level tests on the v2 RTL"
	@echo "  make test-perf     gate 5: PERF-02..13 at the pads of the v2 RTL chip"
	@echo "  make formal        SymbiYosys (tick prove + host_link BMC)"
	@echo "  make synth         Yosys synth; print cell count"
	@echo "  make harden-sta    LibreLane IHP flow through post-route STA (skip GDS/LVS)"
	@echo "  make sta-report    summarize latest harden-sta STA (no harden)"
	@echo "  make clean         remove sim / formal / synth build products"

test: lint test-model test-rtl

test-full: test formal fuzz-seeds

# LibreLane-style pre-flatten check on every info.yaml source file.
lint:
	@echo "=== yosys check -assert (before flatten) ==="
	@yosys -p "read_verilog -sv $(SRC_SV); \
		hierarchy -check -top tick_v1_top; \
		proc; check -assert"
	@echo "=== verilator --lint-only -Wall ==="
	@verilator --lint-only -Wall -Wno-DECLFILENAME \
		--top-module tick_v1_top \
		$(SRC_SV)

test-model:
	cd $(REPO) && $(PYTHON) -m pytest verification/model verification/model2 -q

test-rtl:
	cd $(REPO)/verification/rtl && PATH="$(REPO)/.venv/bin:$$PATH" $(MAKE)

# VER-07: the v2 chip at its pins, post-route netlist (copy
# runs/wokwi/final/pnl/tt_um_larsnitschke_tick.pnl.v to
# verification/gl2/gate_level_netlist.v first, as the GDS action does).
test-gl:
	@test -n "$(PDK_ROOT)" || (echo "PDK_ROOT not set"; exit 1)
	cd $(REPO)/verification/gl2 && $(MAKE) GATES=yes

# The same pin-level tests on the RTL.
test-pins:
	cd $(REPO)/verification/gl2 && $(MAKE)

formal:
	cd $(REPO)/verification/formal && sby -f tick.sby && sby -f host_link.sby

# Three fixed seeds × 1000 programs × 500 cycles (ISS↔RTL lockstep).
FUZZ_SEEDS ?= 0xb22df2b2 0xc0ffee01 0xdead4a11
fuzz-seeds:
	@cd $(REPO)/verification/rtl && PATH="$(REPO)/.venv/bin:$$PATH" && \
	for seed in $(FUZZ_SEEDS); do \
	  echo "=== fuzz seed $$seed ==="; \
	  make COCOTB_TEST_MODULES=test_random_lockstep COCOTB_TESTCASE=iss_rtl_random_lockstep \
	    TICK_RTL_FUZZ_SEED=$$seed TICK_RTL_FUZZ_N=1000 TICK_RTL_FUZZ_CYC=500 || exit 1; \
	done

synth:
	@mkdir -p $(REPO)/synth
	@yosys -p "read_verilog -sv $(SRC_SV); \
		hierarchy -top tick_v1_top; proc; opt; \
		synth -top tick_v1_top; \
		tee -o $(REPO)/synth/tick_yosys_stat.txt stat" \
		> $(REPO)/synth/tick_yosys.log 2>&1; \
	echo "--- cell count ---"; \
	grep -E 'Number of cells|Chip area|^[[:space:]]+[0-9]+ cells$$' $(REPO)/synth/tick_yosys_stat.txt | head -20

# IHP LibreLane harden through post-route STA only (matches CI gds.yaml PDK/flow).
# Env: HARDEN_ROOT (default ~/tick-harden), PDK_ROOT, HARDEN_PYTHON.
# Outputs: runs/wokwi/ (gitignored). Skips GDS/LVS/viewer.
harden-sta:
	$(REPO)/scripts/harden-sta.sh

# Read latest runs/wokwi/*-openroad-stapostpnr; optional LABEL=... appends history row.
sta-report:
	$(PYTHON) $(REPO)/scripts/sta-report.py $(if $(LABEL),--label "$(LABEL)",)

clean:
	cd $(REPO)/verification/rtl && $(MAKE) clean || true
	rm -rf $(REPO)/verification/formal/tick_prove $(REPO)/verification/formal/tick
	rm -rf $(REPO)/verification/formal/host_link_bmc $(REPO)/verification/formal/host_link_prove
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
