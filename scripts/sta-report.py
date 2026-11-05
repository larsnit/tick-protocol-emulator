#!/usr/bin/env python3
"""Summarize the latest local LibreLane post-route STA run (make harden-sta)."""
from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path


CORNERS = (
    ("slow", "nom_slow_1p08V_125C"),
    ("typ", "nom_typ_1p20V_25C"),
    ("fast", "nom_fast_1p32V_m40C"),
)


def find_run(repo: Path) -> Path:
    wokwi = repo / "runs" / "wokwi"
    if not wokwi.is_dir():
        raise SystemExit("error: no runs/wokwi — run make harden-sta first")
    stas = sorted(wokwi.glob("*-openroad-stapostpnr"))
    if not stas:
        raise SystemExit("error: no *-openroad-stapostpnr under runs/wokwi")
    return stas[-1]


def parse_summary(path: Path) -> dict[str, dict[str, float]]:
    """Parse summary.rpt rows into corner -> metrics."""
    text = path.read_text()
    out: dict[str, dict[str, float]] = {}
    # Row: │ name │ hold_wns │ … │ setup_wns │ … │ setup_tns │ setup_vio │ …
    row_re = re.compile(
        r"│\s*(Overall|nom_\S+)\s*│"
        r"\s*([-\d.]+)\s*│"  # hold WNS
        r"[^│]*│[^│]*│[^│]*│[^│]*│"
        r"\s*([-\d.]+)\s*│"  # setup WNS
        r"[^│]*│"
        r"\s*([-\d.]+|[-]?\d+\.\d*…)\s*│"  # setup TNS (may truncate)
        r"\s*(\d+)\s*│"  # setup vio
    )
    for m in row_re.finditer(text):
        name, hold, setup, tns_s, vio = m.groups()
        tns_s = tns_s.replace("…", "")
        try:
            tns = float(tns_s)
        except ValueError:
            tns = float("nan")
        out[name] = {
            "hold_wns": float(hold),
            "setup_wns": float(setup),
            "setup_tns": tns,
            "setup_vio": int(vio),
        }
    return out


def _rpt_value(path: Path) -> float:
    # last "name: value" line
    val = None
    for line in path.read_text().splitlines():
        if ":" in line and not line.startswith("=") and not line.startswith("Worst") and not line.startswith("Total"):
            try:
                val = float(line.split(":")[-1].strip())
            except ValueError:
                pass
    if val is None:
        raise ValueError(f"no numeric value in {path}")
    return val


def corner_files(sta: Path, corner: str) -> dict[str, float]:
    """WNS from ws.max (can be positive); TNS from tns.max; violators; hold from summary preferred."""
    d = sta / corner
    # wns.max is 0 when all paths MET; ws.max is the true worst slack.
    setup_wns = _rpt_value(d / "ws.max.rpt") if (d / "ws.max.rpt").exists() else _rpt_value(
        d / "wns.max.rpt"
    )
    setup_tns = _rpt_value(d / "tns.max.rpt")
    viol = d / "violator_list.rpt"
    vio = 0
    if viol.exists():
        vio = sum(1 for line in viol.read_text().splitlines() if line.startswith("[setup"))
    hold_wns = float("nan")
    if (d / "ws.min.rpt").exists():
        hold_wns = _rpt_value(d / "ws.min.rpt")
    elif (d / "wns.min.rpt").exists():
        hold_wns = _rpt_value(d / "wns.min.rpt")
    return {
        "hold_wns": hold_wns,
        "setup_wns": setup_wns,
        "setup_tns": setup_tns,
        "setup_vio": vio,
    }


def parse_paths(max_rpt: Path, limit: int = 2000):
    text = max_rpt.read_text()
    chunks = re.split(r"\n(?=Startpoint:)", text)
    paths = []
    for ch in chunks:
        if not ch.startswith("Startpoint:"):
            continue
        m_start = re.search(r"Startpoint:\s+(\S+)", ch)
        m_end = re.search(r"Endpoint:\s+(\S+)", ch)
        m_slack = re.search(r"([-0-9.]+)\s+slack\s+\((VIOLATED|MET)\)", ch)
        if not (m_start and m_end and m_slack):
            continue
        nets = re.findall(r"^\s+(\S+)\s+\(net\)\s*$", ch, re.M)
        start_net = next(
            (n for n in nets if n.startswith("core.") or "host_tx" in n),
            nets[0] if nets else m_start.group(1),
        )
        end_net = None
        for n in reversed(nets):
            if n.startswith("core.") or n.startswith("uio") or n.startswith("uo"):
                end_net = n
                break
        if end_net is None:
            end_net = nets[-1] if nets else m_end.group(1)
        paths.append(
            {
                "slack": float(m_slack.group(1)),
                "violated": m_slack.group(2) == "VIOLATED",
                "start": start_net,
                "end": end_net,
            }
        )
        if len(paths) >= limit and limit > 0:
            # still need all violated for top pairs — parse all
            pass
    # re-parse without limit for accuracy on large files is fine (~2k paths)
    return paths


def top_pairs(paths, n: int = 5):
    viol = [p for p in paths if p["violated"]]
    viol.sort(key=lambda p: p["slack"])
    # collapse identical start→end, keep worst slack + count
    best: dict[tuple[str, str], dict] = {}
    for p in viol:
        key = (p["start"], p["end"])
        if key not in best:
            best[key] = {"slack": p["slack"], "count": 1, "start": p["start"], "end": p["end"]}
        else:
            best[key]["count"] += 1
            if p["slack"] < best[key]["slack"]:
                best[key]["slack"] = p["slack"]
    ranked = sorted(best.values(), key=lambda x: (x["slack"], -x["count"]))
    return ranked[:n]


def stdcell_count(repo: Path) -> int | None:
    metrics = repo / "runs" / "wokwi" / "final" / "metrics.csv"
    if not metrics.exists():
        cands = list((repo / "runs" / "wokwi").glob("**/metrics.csv"))
        metrics = cands[-1] if cands else None
    if not metrics or not metrics.exists():
        return None
    with metrics.open() as f:
        rows = {r[0]: r[1] for r in csv.reader(f) if len(r) >= 2}
    if "design__instance__count__stdcell" in rows:
        return int(float(rows["design__instance__count__stdcell"]))
    if "design__instance__count" in rows:
        return int(float(rows["design__instance__count"]))
    return None


def append_history(repo: Path, label: str, slow: dict, cells: int | None) -> None:
    hist = repo / "runs" / "sta-history.tsv"
    hist.parent.mkdir(parents=True, exist_ok=True)
    new_file = not hist.exists()
    with hist.open("a") as f:
        if new_file:
            f.write("change\tslow_wns\tslow_tns\tslow_vio\tcells\n")
        cells_s = "" if cells is None else str(cells)
        f.write(
            f"{label}\t{slow['setup_wns']:.4f}\t{slow['setup_tns']:.2f}\t"
            f"{int(slow['setup_vio'])}\t{cells_s}\n"
        )


def print_history(repo: Path) -> None:
    hist = repo / "runs" / "sta-history.tsv"
    if not hist.exists():
        return
    print("\n=== experiment table (runs/sta-history.tsv) ===")
    rows = list(csv.DictReader(hist.open(), delimiter="\t"))
    print(f"{'change':<28} {'slow WNS':>10} {'TNS':>10} {'vio':>6} {'cells':>8}")
    for r in rows:
        print(
            f"{r['change']:<28} {float(r['slow_wns']):>10.4f} "
            f"{float(r['slow_tns']):>10.2f} {int(float(r['slow_vio'])):>6} "
            f"{r['cells']:>8}"
        )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--repo",
        type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    ap.add_argument(
        "--label",
        default="",
        help="If set, append this row to runs/sta-history.tsv",
    )
    ap.add_argument("--history", action="store_true", help="Print history table only")
    args = ap.parse_args()
    repo = args.repo.resolve()

    if args.history:
        print_history(repo)
        return 0

    sta = find_run(repo)
    print(f"run: {sta.relative_to(repo)}")

    summary = parse_summary(sta / "summary.rpt") if (sta / "summary.rpt").exists() else {}

    print("\n=== setup / hold by corner ===")
    print(f"{'corner':<8} {'setup WNS':>10} {'setup TNS':>12} {'vio':>6} {'hold WNS':>10}")
    slow_metrics = None
    for label, corner in CORNERS:
        if not (sta / corner).is_dir():
            print(f"{label:<8} (missing)")
            continue
        m = corner_files(sta, corner)
        # Hold WNS: summary row is more reliable than wns.min (often 0 when MET).
        if corner in summary:
            m["hold_wns"] = summary[corner]["hold_wns"]
            if summary[corner]["setup_vio"] and not m["setup_vio"]:
                m["setup_vio"] = summary[corner]["setup_vio"]
        print(
            f"{label:<8} {m['setup_wns']:>10.4f} {m['setup_tns']:>12.2f} "
            f"{int(m['setup_vio']):>6} {m['hold_wns']:>10.4f}"
        )
        if label == "slow":
            slow_metrics = m

    cells = stdcell_count(repo)
    print(f"\nstdcell count: {cells if cells is not None else 'n/a'}")

    max_rpt = sta / "nom_slow_1p08V_125C" / "max.rpt"
    if max_rpt.exists():
        paths = parse_paths(max_rpt)
        pairs = top_pairs(paths, 5)
        print("\n=== top 5 failing start → end (slow setup) ===")
        for i, p in enumerate(pairs, 1):
            print(
                f"{i}. WNS={p['slack']:8.4f}  n={p['count']:3d}  "
                f"{p['start']} → {p['end']}"
            )
    else:
        print("warning: max.rpt missing; skip path pairs", file=sys.stderr)

    if args.label and slow_metrics is not None:
        append_history(repo, args.label, slow_metrics, cells)
        print(f"\nappended history label={args.label!r}")

    print_history(repo)
    return 0


if __name__ == "__main__":
    sys.exit(main())
