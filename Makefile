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
	$(REPO)/src/tt_um_larsnitschke_tick.sv

.PHONY: help test test-full test-model test-rtl test-gl formal synth lint clean fuzz-seeds harden-sta sta-report

help:
	@echo "Targets:"
	@echo "  make test          lint + ISS pytest + cocotb RTL (~30 s)"
	@echo "  make test-full     test + formal + 1000×500 fuzz on three seeds"
	@echo "  make lint          Yosys check -assert + verilator -Wall (pre-flatten)"
	@echo "  make test-model    pytest verification/model"
	@echo "  make test-rtl      cocotb RTL (verification/rtl; auto-discovers test_*.py)"
	@echo "  make test-gl       gate-level cocotb (needs PDK_ROOT, netlist)"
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
		hierarchy -check -top tt_um_larsnitschke_tick; \
		proc; check -assert"
	@echo "=== verilator --lint-only -Wall ==="
	@verilator --lint-only -Wall -Wno-DECLFILENAME \
		--top-module tt_um_larsnitschke_tick \
		$(SRC_SV)

test-model:
	cd $(REPO) && $(PYTHON) -m pytest verification/model verification/model2 -q

test-rtl:
	cd $(REPO)/verification/rtl && PATH="$(REPO)/.venv/bin:$$PATH" $(MAKE)

test-gl:
	@test -n "$(PDK_ROOT)" || (echo "PDK_ROOT not set"; exit 1)
	cd $(REPO)/verification/rtl && $(MAKE) GATES=yes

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
		hierarchy -top tt_um_larsnitschke_tick; proc; opt; \
		synth -top tt_um_larsnitschke_tick; \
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
