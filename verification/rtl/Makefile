# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
THIS_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
SRC_DIR = $(THIS_DIR)../../src
PROJECT_SOURCES = host_fifo.sv tick_imem.sv tick_cfg.sv tick_timer.sv tick_events.sv tick_queue.sv tick_issue.sv tick_core.sv host_spi.sv tt_um_larsnitschke_tick.sv

ifneq ($(GATES),yes)

# RTL simulation:
SIM_BUILD				= sim_build/rtl
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl
COMPILE_ARGS    += -DGL_TEST
COMPILE_ARGS    += -DFUNCTIONAL
COMPILE_ARGS    += -DSIM
VERILOG_SOURCES += $(PDK_ROOT)/ihp-sg13cmos5l/libs.ref/sg13cmos5l_io/verilog/sg13cmos5l_io.v
VERILOG_SOURCES += $(PDK_ROOT)/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v
VERILOG_SOURCES += $(PDK_ROOT)/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_udp.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(THIS_DIR)gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(THIS_DIR)tb.v
TOPLEVEL = tb

# Auto-discover cocotb modules: every test_*.py in this directory (not lib/).
COCOTB_TEST_MODULES := $(shell cd $(THIS_DIR) && ls -1 test_*.py 2>/dev/null | sed 's/\.py$$//' | paste -sd, -)

# Assembler / ISS / checkers / rtl.lib
# Do not put verification/model ahead of this dir — same feature basenames as pytest.
export PYTHONPATH := $(THIS_DIR)../../sw:$(THIS_DIR)../../verification:$(THIS_DIR):$(THIS_DIR)lib:$(PYTHONPATH)

# Prefer project venv cocotb (CI and local).
REPO_ROOT := $(THIS_DIR)../..
COCOTB_CONFIG := $(shell \
	if [ -x "$(REPO_ROOT)/.venv/bin/cocotb-config" ]; then \
		echo "$(REPO_ROOT)/.venv/bin/cocotb-config"; \
	else echo cocotb-config; fi)

# include cocotb's make rules to take care of the simulator setup
include $(shell $(COCOTB_CONFIG) --makefiles)/Makefile.sim
