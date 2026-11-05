#!/usr/bin/env bash
# Local IHP harden through post-route STA only (same flow/PDK as CI gds.yaml).
# Skips GDS streamout, LVS, and viewer steps via --to OpenROAD.STAPostPNR.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
HARDEN_ROOT="${HARDEN_ROOT:-$HOME/tick-harden}"
# Prefer ~/tick-harden/pdk (IHP). Ignore a shell PDK_ROOT that only has sky130/ciel.
_DEFAULT_PDK="$HARDEN_ROOT/pdk"
if [[ -n "${PDK_ROOT:-}" && -f "$PDK_ROOT/ihp-sg13cmos5l/SOURCES" ]]; then
  :
elif [[ -f "$_DEFAULT_PDK/ihp-sg13cmos5l/SOURCES" ]]; then
  if [[ -n "${PDK_ROOT:-}" && "$PDK_ROOT" != "$_DEFAULT_PDK" ]]; then
    echo "note: ignoring PDK_ROOT=$PDK_ROOT (no ihp-sg13cmos5l); using $_DEFAULT_PDK" >&2
  fi
  PDK_ROOT="$_DEFAULT_PDK"
else
  PDK_ROOT="${PDK_ROOT:-$_DEFAULT_PDK}"
fi
export PDK_ROOT
PYTHON="${HARDEN_PYTHON:-$HARDEN_ROOT/venv/bin/python}"
LIBRELANE_IMAGE="${LIBRELANE_IMAGE:-ghcr.io/librelane/librelane:3.1.0.dev3}"

if [[ ! -x "$PYTHON" ]]; then
  echo "error: LibreLane venv not found at $PYTHON" >&2
  echo "  Expected: python3.11 -m venv \$HARDEN_ROOT/venv && pip install librelane==3.1.0.dev3" >&2
  exit 1
fi
if [[ ! -f "$PDK_ROOT/ihp-sg13cmos5l/SOURCES" ]]; then
  echo "error: PDK missing at $PDK_ROOT/ihp-sg13cmos5l (CI rev in SOURCES)" >&2
  echo "  Install with install_sg13cmos5l.sh into HARDEN_ROOT/pdk (default: $HOME/tick-harden/pdk)" >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "error: cannot talk to Docker daemon" >&2
  exit 1
fi

cd "$REPO"

# Same user_config as tt/tt_tool.py --ihp --create-user-config (no full tt deps).
"$PYTHON" - <<'PY'
import json
from pathlib import Path
import yaml

repo = Path(".").resolve()
info = yaml.safe_load((repo / "info.yaml").read_text())
tiles = info["project"]["tiles"]
sources = info["project"]["source_files"]
top = info["project"]["top_module"]
tile_sizes = yaml.safe_load(
    (repo / "tt/tech/ihp-sg13cmos5l/tile_sizes.yaml").read_text()
)
user = {
    "DESIGN_NAME": top,
    "VERILOG_FILES": [f"dir::{s}" for s in sources],
    "DIE_AREA": tile_sizes[tiles],
    "FP_DEF_TEMPLATE": f"dir::../tt/tech/ihp-sg13cmos5l/def/tt_block_{tiles}_pgvdd.def",
    "VDD_PIN": "VPWR",
    "GND_PIN": "VGND",
    "RT_MAX_LAYER": "Metal4",
}
(repo / "src/user_config.json").write_text(json.dumps(user, indent=2) + "\n")
cfg = json.loads((repo / "src/config.json").read_text())
# Drop comment-only keys LibreLane ignores; keep everything else like tt merge.
merged = {k: v for k, v in cfg.items() if k != "//"}
merged.update(user)
(repo / "src/config_merged.json").write_text(json.dumps(merged, indent=2) + "\n")
print("wrote src/user_config.json and src/config_merged.json")
print("  DIE_AREA=", user["DIE_AREA"])
print("  FP_DEF_TEMPLATE=", user["FP_DEF_TEMPLATE"])
PY

rm -rf runs/wokwi
mkdir -p runs/wokwi

echo "=== harden-sta ==="
echo "  PDK_ROOT=$PDK_ROOT"
echo "  image=$LIBRELANE_IMAGE"
echo "  stop-at=OpenROAD.STAPostPNR"
echo "  SOURCES=$(cat "$PDK_ROOT/ihp-sg13cmos5l/SOURCES")"
docker image inspect "$LIBRELANE_IMAGE" --format '  arch={{.Os}}/{{.Architecture}} size={{.Size}}' || {
  echo "pulling $LIBRELANE_IMAGE ..."
  docker pull "$LIBRELANE_IMAGE"
}

START=$(date +%s)
# Match CI tt_tool --harden --ihp: pdk-root before --dockerized (mount), then again after.
# --to OpenROAD.STAPostPNR skips Magic/KLayout streamout, LVS, viewer, violation checkers.
"$PYTHON" -m librelane \
  --pdk-root "$PDK_ROOT" \
  --docker-no-tty \
  --dockerized \
  --pdk-root "$PDK_ROOT" \
  --manual-pdk \
  --pdk ihp-sg13cmos5l \
  --run-tag wokwi \
  --force-run-dir runs/wokwi \
  --overwrite \
  --to OpenROAD.STAPostPNR \
  src/config_merged.json
END=$(date +%s)

STA_DIR=$(find runs/wokwi -maxdepth 1 -type d -name '*-openroad-stapostpnr' 2>/dev/null | head -1 || true)
echo
echo "=== runtime $((END - START))s ==="
if [[ -n "${STA_DIR:-}" && -f "$STA_DIR/summary.rpt" ]]; then
  echo "=== STA summary ($STA_DIR/summary.rpt) ==="
  cat "$STA_DIR/summary.rpt"
else
  echo "warning: post-route STA summary not found" >&2
fi
