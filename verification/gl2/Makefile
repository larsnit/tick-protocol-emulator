# Gate-level (and RTL) cocotb tests of the v2 chip through its Tiny Tapeout pins
# (VER-07). The GDS action copies the post-route netlist here as
# gate_level_netlist.v and runs `make GATES=yes`. Plain `make` runs the same
# tests on the RTL. Both run on Icarus.

.DEFAULT_GOAL := sim
TOPLEVEL_LANG ?= verilog
THIS_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
SRC_DIR = $(THIS_DIR)../../src

ifneq ($(GATES),yes)

# RTL simulation: the source list of info.yaml, in order. Icarus cannot read
# the v2 SystemVerilog, so yosys-slang elaborates it into plain Verilog first.
SIM ?= icarus
SIM_BUILD = sim_build/rtl
PROJECT_SOURCES := $(shell grep -o '"v2/[^"]*"' $(THIS_DIR)../../info.yaml | tr -d '"')
RTL_V := $(THIS_DIR)sim_build/rtl_elab.v
VERILOG_SOURCES += $(RTL_V)
$(RTL_V): $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))
	mkdir -p $(dir $@)
	yosys -m slang -q -p "read_slang $^ --top tt_um_larsnitschke_tick; proc; bwmuxmap; opt_clean; write_verilog -noattr $@"
$(SIM_BUILD)/sim.vvp: $(RTL_V)

else

# Gate level simulation:
SIM ?= icarus
SIM_BUILD = sim_build/gl
COMPILE_ARGS += -DGL_TEST
COMPILE_ARGS += -DFUNCTIONAL
COMPILE_ARGS += -DSIM
VERILOG_SOURCES += $(PDK_ROOT)/ihp-sg13cmos5l/libs.ref/sg13cmos5l_io/verilog/sg13cmos5l_io.v
CELLS_SRC := $(PDK_ROOT)/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v
# Icarus 12 does not drive the models' delayed_* timing-check signals: use a
# patched copy (cells_for_icarus.py) so the flip-flops simulate. Icarus 13
# (what the Tiny Tapeout GL action installs) drives them itself, and the
# extra assign would make them X, so it takes the models unchanged.
IVERILOG_MAJOR := $(shell iverilog -V 2>/dev/null | sed -n 's/^Icarus Verilog version \([0-9]*\).*/\1/p')
ifeq ($(shell [ "0$(IVERILOG_MAJOR)" -lt 13 ] && echo old),old)
CELLS_V := $(THIS_DIR)sim_build/sg13cmos5l_stdcell_icarus.v
$(CELLS_V): $(CELLS_SRC) $(THIS_DIR)cells_for_icarus.py
	mkdir -p $(dir $@)
	python3 $(THIS_DIR)cells_for_icarus.py $< $@
$(SIM_BUILD)/sim.vvp: $(CELLS_V)
else
CELLS_V := $(CELLS_SRC)
endif
VERILOG_SOURCES += $(CELLS_V)
VERILOG_SOURCES += $(PDK_ROOT)/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_udp.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(THIS_DIR)gate_level_netlist.v

# Timing-annotated run: SDF=<file> (an SDF from signoff STA, e.g.
# runs/<tag>/*-openroad-stapostpnr/nom_slow_1p08V_125C/*.sdf). The cell
# models' specify paths take the SDF delays; CLK_NS sets the clock period.
ifneq ($(SDF),)
COMPILE_ARGS += -gspecify -DSDF_FILE=\"$(abspath $(SDF))\"
SIM_BUILD = sim_build/gl_sdf
endif

endif

COMPILE_ARGS += -I$(SRC_DIR)

VERILOG_SOURCES += $(THIS_DIR)tb.v
TOPLEVEL = tb
COCOTB_TEST_MODULES = test_gl

# assembler, cfg2 and the reference-program loader
export PYTHONPATH := $(THIS_DIR):$(THIS_DIR)../../sw:$(THIS_DIR)../../verification/model2:$(PYTHONPATH)

REPO_ROOT := $(THIS_DIR)../..
COCOTB_CONFIG := $(shell \
	if [ -x "$(REPO_ROOT)/.venv/bin/cocotb-config" ]; then \
		echo "$(REPO_ROOT)/.venv/bin/cocotb-config"; \
	else echo cocotb-config; fi)

include $(shell $(COCOTB_CONFIG) --makefiles)/Makefile.sim
