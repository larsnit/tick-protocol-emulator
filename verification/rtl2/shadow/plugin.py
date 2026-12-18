"""pytest plugin: run any ISS test with the RTL lanes as a shadow.

    pytest -p rtl2.shadow.plugin verification/model2 ...

Each test's chips are compared cycle by cycle (shadow.py). A test that passes
on the ISS but whose shadow mismatched is reported as failed, with the first
mismatching cycle and fields. The summary counts clean, mismatched and
not-compared tests (a test that never steps a chip compares nothing and is
listed, never counted as a pass).
"""

from __future__ import annotations

import json
import os
from collections import Counter

import pytest

from . import shadow

_results: dict[str, dict] = {}


def pytest_configure(config):
    # TICK_SHADOW=g1: lanes only, requests from the ISS core; g2 (default):
    # core + IMEM + DMEM + lanes (gate 2); g3: the SoC, g2 plus configuration
    # storage and the four host FIFOs (gate 3; `make test-shadow` uses g3).
    shadow.install(os.environ.get("TICK_SHADOW", "g2"))


def pytest_unconfigure(config):
    shadow.uninstall()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    if call.when != "call":
        return
    rep = outcome.get_result()
    pairs = shadow.finish_all()
    compared = sum(sh.compared for _, sh in pairs)
    mm = [sh.mismatch for _, sh in pairs if sh.mismatch is not None]
    first = min(mm, key=lambda m: m.cycle) if mm else None
    _results[item.nodeid] = {
        "iss": rep.outcome,
        "chips": len(pairs),
        "compared_cycles": compared,
        "mismatch_cycle": first.cycle if first else None,
        "mismatch_fields": [d[0] for d in first.diffs] if first else [],
    }
    if first is not None and rep.outcome == "passed":
        rep.outcome = "failed"
        rep.longrepr = str(first)


def pytest_terminal_summary(terminalreporter):
    if not _results:
        return
    clean = [k for k, r in _results.items() if r["iss"] == "passed" and r["mismatch_cycle"] is None and r["compared_cycles"]]
    mism = [k for k, r in _results.items() if r["mismatch_cycle"] is not None]
    none = [k for k, r in _results.items() if not r["compared_cycles"]]
    fields = Counter(f.rsplit("_t", 1)[0] for k in mism for f in _results[k]["mismatch_fields"])
    tr = terminalreporter
    tr.section(f"RTL shadow ({shadow._level})")
    tr.write_line(f"clean: {len(clean)}   mismatched: {len(mism)}   not compared: {len(none)}")
    tr.write_line(f"cycles compared: {sum(r['compared_cycles'] for r in _results.values())}")
    if fields:
        tr.write_line("first-mismatch fields: " + ", ".join(f"{k} {v}" for k, v in fields.most_common()))
    out = os.environ.get("TICK_SHADOW_JSON")
    if out:
        with open(out, "w") as f:
            json.dump(_results, f, indent=1, sort_keys=True)
