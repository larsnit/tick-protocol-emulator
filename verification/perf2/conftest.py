"""Gate 5: paths for the model2 helpers (progs) and the rtl2 shadow benches.

`progs` does `from conftest import make_cfg`; under pytest this directory's
conftest is the module named `conftest`, so it re-exports model2's helpers.
"""

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE.parent, HERE.parent / "model2", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

_spec = importlib.util.spec_from_file_location("model2_conftest", HERE.parent / "model2" / "conftest.py")
_m2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_m2)
globals().update({k: v for k, v in vars(_m2).items() if not k.startswith("_")})
