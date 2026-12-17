"""Build the shadow RTL model (Verilator) into a shared library for ctypes.

    python verification/rtl2/shadow/build.py [--top-src DIR]

Rebuilds only when an RTL source, layout.py, gen_top.py or model.cpp is newer
than the library. Output: verification/rtl2/shadow/build/libtk2shadow.so
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BUILD = HERE / "build"
LIB = BUILD / "libtk2shadow.so"

sys.path.insert(0, str(HERE))
from layout import IN_W, OUT_W  # noqa: E402


def rtl_sources(src_dir: Path | None = None) -> list[Path]:
    """tk2_pkg.sv first, then every other src/v2/*.sv (sorted)."""
    d = src_dir or (REPO / "src" / "v2")
    files = sorted(p for p in d.glob("*.sv") if p.name != "tk2_pkg.sv")
    return [d / "tk2_pkg.sv"] + files


def _stale(srcs: list[Path]) -> bool:
    if not LIB.exists():
        return True
    t = LIB.stat().st_mtime
    deps = srcs + [HERE / "layout.py", HERE / "gen_top.py", HERE / "model.cpp", HERE / "build.py"]
    return any(p.stat().st_mtime > t for p in deps)


def build(src_dir: Path | None = None, lib: Path | None = None, force: bool = False) -> Path:
    srcs = rtl_sources(src_dir)
    out_lib = lib or LIB
    if not force and lib is None and not _stale(srcs):
        return LIB
    tag = out_lib.stem
    obj = BUILD / f"obj_{tag}"
    BUILD.mkdir(exist_ok=True)
    top = BUILD / f"shadow_top_{tag}.sv"
    subprocess.run([sys.executable, str(HERE / "gen_top.py"), str(top)], check=True)
    vflags = [
        "verilator", "--cc", "--build", "-O3", "--x-assign", "unique", "--x-initial", "unique",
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
        f"-DSHADOW_IN_W={IN_W}", f"-DSHADOW_OUT_W={OUT_W}",
        f"-I{obj}", f"-I{root}/include", f"-I{root}/include/vltstd",
        str(HERE / "model.cpp"), str(obj / "Vshadow_top__ALL.a"), str(obj / "libverilated.a"),
        "-pthread", "-o", str(out_lib),
    ]
    subprocess.run(cxx, check=True)
    return out_lib


if __name__ == "__main__":
    print(build(force="--force" in sys.argv))
