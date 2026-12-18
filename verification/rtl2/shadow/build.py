"""Build the shadow RTL model (Verilator) into a shared library for ctypes.

    python verification/rtl2/shadow/build.py [--force] [--level g1|g2]

Level g1 wraps tk2_lanes (layout.py, gen_top.py); level g2 wraps tk2_cluster
(layout2.py, gen_top2.py) and adds the IMEM/DMEM backdoor. Rebuilds only when
an RTL source or a harness file is newer than the library. Output:
verification/rtl2/shadow/build/libtk2shadow.so (g1), libtk2shadow_g2.so (g2).
"""

from __future__ import annotations

import fcntl
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BUILD = HERE / "build"
LIB = BUILD / "libtk2shadow.so"

sys.path.insert(0, str(HERE))
import layout  # noqa: E402
import layout2  # noqa: E402

LEVELS = {
    "g1": (layout, "gen_top.py", BUILD / "libtk2shadow.so"),
    "g2": (layout2, "gen_top2.py", BUILD / "libtk2shadow_g2.so"),
}


def rtl_sources(src_dir: Path | None = None) -> list[Path]:
    """tk2_pkg.sv first, then every other src/v2/*.sv (sorted)."""
    d = src_dir or (REPO / "src" / "v2")
    files = sorted(p for p in d.glob("*.sv") if p.name != "tk2_pkg.sv")
    return [d / "tk2_pkg.sv"] + files


def _stale(srcs: list[Path], lib: Path) -> bool:
    if not lib.exists():
        return True
    t = lib.stat().st_mtime
    deps = srcs + [HERE / n for n in ("layout.py", "layout2.py", "gen_top.py", "gen_top2.py",
                                      "model.cpp", "build.py")]
    return any(p.stat().st_mtime > t for p in deps)


def build(src_dir: Path | None = None, lib: Path | None = None, force: bool = False,
          level: str = "g1") -> Path:
    """Serialised across processes (parallel test runs share build/)."""
    BUILD.mkdir(exist_ok=True)
    with open(BUILD / ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        return _build(src_dir, lib, force, level)


def _build(src_dir, lib, force, level) -> Path:
    lay, gen, default_lib = LEVELS[level]
    srcs = rtl_sources(src_dir)
    out_lib = lib or default_lib
    if not force and lib is None and not _stale(srcs, default_lib):
        return default_lib
    tag = out_lib.stem
    obj = BUILD / f"obj_{tag}"
    BUILD.mkdir(exist_ok=True)
    top = BUILD / f"shadow_top_{tag}.sv"
    subprocess.run([sys.executable, str(HERE / gen), str(top)], check=True)
    vflags = [
        "verilator", "--cc", "--build", "-O3", "--x-assign", "unique", "--x-initial", "unique", "--threads", "1",
        "-Wno-fatal",
        "--top-module", "shadow_top", "--Mdir", str(obj),
        "-CFLAGS", "-fPIC -O2", "-j", str(os.cpu_count() or 2),
        *map(str, srcs), str(top),
    ]
    subprocess.run(vflags, check=True, stdout=subprocess.DEVNULL)
    root = subprocess.run(["verilator", "--getenv", "VERILATOR_ROOT"], check=True,
                          capture_output=True, text=True).stdout.strip()
    cxx = [
        "g++", "-std=c++17", "-shared", "-fPIC", "-O2",
        f"-DSHADOW_IN_W={lay.IN_W}", f"-DSHADOW_OUT_W={lay.OUT_W}",
        *(["-DSHADOW_MEM"] if level == "g2" else []),
        f"-I{obj}", f"-I{root}/include", f"-I{root}/include/vltstd",
        str(HERE / "model.cpp"), str(obj / "Vshadow_top__ALL.a"), str(obj / "libverilated.a"),
        "-pthread", "-o", str(out_lib),
    ]
    subprocess.run(cxx, check=True)
    return out_lib


if __name__ == "__main__":
    lvl = sys.argv[sys.argv.index("--level") + 1] if "--level" in sys.argv else "g1"
    print(build(force="--force" in sys.argv, level=lvl))
