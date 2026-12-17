"""Load the v2 reference programs (sw/programs/v2) and their config headers.

The header is the only source of configuration (G0-5: no config hard-coded in
tests). A test may pass parameters (baud, ...) that the header's expressions
use, and may override single keys only where the test's purpose is to vary
them (named in the test)."""

from __future__ import annotations

import json
from pathlib import Path

from tick.assembler import link_threads
from tick.isa import MissPolicy, PinMode, TickSource

from conftest import make_cfg

ROOT = Path(__file__).resolve().parents[2]
PROG = ROOT / "sw" / "programs" / "v2"
F_CLK = 50e6

_MODES = {"PP": PinMode.PUSHPULL, "OD": PinMode.OPENDRAIN, "IN": PinMode.INPUT}


def source(name: str) -> str:
    return (PROG / f"{name}.asm").read_text()


def header(name: str) -> dict:
    lines = [ln[2:] for ln in source(name).splitlines() if ln.startswith(";@")]
    return json.loads("\n".join(lines))


def _ev(v, env):
    if isinstance(v, str) and not v.startswith("@"):
        return eval(v, {"round": round, "int": int, "max": max, "min": min}, env)  # noqa: S307
    return v


def thread_cfg(name: str, t: int, symbols: dict, params: dict, override: dict | None = None) -> dict:
    h = header(name)
    env = {"f": F_CLK, **h.pop("defaults", {}), **params}
    d: dict = {}
    for k, v in h.items():
        if k == "defaults":
            continue
        if k == "pins":
            d["pins"] = [
                {
                    "physical": int(_ev(p.get("physical", 4 * t + i), env)),
                    "mode": _MODES[p["mode"]],
                    "idle": int(_ev(p.get("idle", 1), env)),
                    "glitch_filter": p.get("glitch_filter", False),
                }
                for i, p in enumerate(v)
            ]
        elif k == "events":
            evs = []
            for e in v:
                e = dict(e)
                if isinstance(e.get("vector"), str):
                    e["vector"] = symbols[f"t{t}.{e['vector'][1:]}"]
                evs.append(e)
            d["events"] = evs
        elif k == "tick_source":
            d[k] = TickSource[v]
        elif k == "miss_policy":
            d[k] = {"FLAG": MissPolicy.FLAG, "TRAP": MissPolicy.TRAP,
                    "DEFAULT": MissPolicy.SEND_DEFAULT, "STRETCH": MissPolicy.STRETCH}[v]
        elif k in ("cpol", "cpha", "clk_en", "msb_first", "clk_follow", "arb_trap"):
            d[k] = bool(_ev(v, env))
        elif isinstance(v, str) and v.startswith("@"):
            d[k] = symbols[f"t{t}.{v[1:]}"]
        else:
            d[k] = _ev(v, env)
    if isinstance(d.get("per"), (int, float)):
        d["per"] = float(d["per"])
    if "phase" in d:
        d["phase"] = int(d["phase"])
    d.update(override or {})
    return d


def build(t0: str | None, t1: str | None, params: dict | None = None,
          override0: dict | None = None, override1: dict | None = None,
          params0: dict | None = None, params1: dict | None = None):
    """Image + Cfg2 for program t0 on thread 0 and t1 on thread 1 (None: idle).
    ``params`` go to both threads' header expressions, ``params0/1`` to one."""
    params = params or {}
    tparams = [{**params, **(params0 or {})}, {**params, **(params1 or {})}]
    hang = "hang: JMP AL, hang\n"
    srcs = [source(t0) if t0 else hang, source(t1) if t1 else hang]
    img = link_threads(srcs)
    cfgs = [
        thread_cfg(n, t, img.symbols, tparams[t], o) if n else None
        for t, (n, o) in enumerate(((t0, override0), (t1, override1)))
    ]
    cfg = make_cfg(t0=cfgs[0], t1=cfgs[1],
                   start0=img.symbols["t0_start"], start1=img.symbols["t1_start"])
    return img, cfg
