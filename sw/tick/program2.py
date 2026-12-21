"""Build a loadable v2 program from assembly sources with ``;@`` config headers.

The example programs in ``sw/programs/v2`` carry their configuration in a JSON
header (lines starting ``;@``). This module turns one or two such sources (one
per thread) into what the host link loads: the IMEM words and the 0x50-byte
configuration map. It is the same logic as the model tests' loader
(``verification/model2/progs.py`` + ``conftest.make_cfg``), and
``verification/hostlib/test_host2_unit.py`` checks that both give identical bytes
for every example program, so the board runs exactly what the tests ran.

Header expressions may use ``f`` (chip clock in Hz), the header's own
``defaults`` and any parameters passed in (``baud``, ``cpol``, ...).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .assembler import Image, link_threads
from .cfg2 import Cfg2, dict_to_thread_cfg
from .isa import MissPolicy, PinMode, TickSource

PROGRAMS_V2 = Path(__file__).resolve().parents[1] / "programs" / "v2"
F_CLK_DEFAULT = 50e6
IDLE_SOURCE = "hang: JMP AL, hang\n"

_MODES = {"PP": PinMode.PUSHPULL, "OD": PinMode.OPENDRAIN, "IN": PinMode.INPUT}
_MISS = {"FLAG": MissPolicy.FLAG, "TRAP": MissPolicy.TRAP,
         "DEFAULT": MissPolicy.SEND_DEFAULT, "STRETCH": MissPolicy.STRETCH}
_BOOL_KEYS = ("cpol", "cpha", "clk_en", "msb_first", "clk_follow", "arb_trap")


@dataclass
class Program:
    image: Image
    cfg: Cfg2
    names: tuple

    @property
    def words(self) -> list[int]:
        return list(self.image.words)

    def cfg_bytes(self) -> bytes:
        return bytes(self.cfg.to_bytes())

    def enable_mask(self) -> int:
        return sum(1 << t for t, n in enumerate(self.names) if n is not None)


def resolve_source(name_or_path: str) -> Path:
    """``uart_tx`` -> sw/programs/v2/uart_tx.asm; anything else is a path."""
    p = Path(name_or_path)
    if p.suffix == ".asm" and p.exists():
        return p
    q = PROGRAMS_V2 / f"{name_or_path}.asm"
    if q.exists():
        return q
    raise FileNotFoundError(f"no program {name_or_path!r} (not a file, not in {PROGRAMS_V2})")


def header(source: str) -> dict:
    lines = [ln[2:] for ln in source.splitlines() if ln.startswith(";@")]
    return json.loads("\n".join(lines)) if lines else {}


def _ev(v, env):
    if isinstance(v, str) and not v.startswith("@"):
        return eval(v, {"__builtins__": {}, "round": round, "int": int, "max": max, "min": min},  # noqa: S307
                    env)
    return v


def _default_thread(t: int, start_pc: int) -> dict:
    return {"pins": [{"physical": 4 * t + i, "mode": PinMode.PUSHPULL, "idle": 1} for i in range(4)],
            "start_pc": start_pc, "per": 8.0}


def thread_dict(source: str, t: int, symbols: dict, params: dict, f_clk: float) -> dict:
    h = header(source)
    env = {"f": f_clk, **h.pop("defaults", {}), **params}
    d: dict = {}
    for k, v in h.items():
        if k == "pins":
            d["pins"] = [{"physical": int(_ev(p.get("physical", 4 * t + i), env)),
                          "mode": _MODES[p["mode"]],
                          "idle": int(_ev(p.get("idle", 1), env)),
                          "glitch_filter": p.get("glitch_filter", False)}
                         for i, p in enumerate(v)]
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
            d[k] = _MISS[v]
        elif k in _BOOL_KEYS:
            d[k] = bool(_ev(v, env))
        elif isinstance(v, str) and v.startswith("@"):
            d[k] = symbols[f"t{t}.{v[1:]}"]
        else:
            d[k] = _ev(v, env)
    if isinstance(d.get("per"), (int, float)):
        d["per"] = float(d["per"])
    if "phase" in d:
        d["phase"] = int(d["phase"])
    return d


def build(t0: Optional[str], t1: Optional[str] = None, params: Optional[dict] = None,
          params0: Optional[dict] = None, params1: Optional[dict] = None,
          f_clk: float = F_CLK_DEFAULT) -> Program:
    """Program for t0 on thread 0 and t1 on thread 1 (names or paths; None =
    thread idle and not enabled). ``params`` go to both headers, ``params0/1``
    to one."""
    names = (t0, t1)
    srcs = [resolve_source(n).read_text() if n else None for n in names]
    img = link_threads([s if s else IDLE_SOURCE for s in srcs])
    tparams = [{**(params or {}), **(params0 or {})}, {**(params or {}), **(params1 or {})}]
    cfg = Cfg2()
    for t, src in enumerate(srcs):
        d = _default_thread(t, img.symbols[f"t{t}_start"])
        if src:
            d.update(thread_dict(src, t, img.symbols, tparams[t], f_clk))
        cfg.threads[t] = dict_to_thread_cfg(d)
    return Program(image=img, cfg=cfg, names=names)
