#!/usr/bin/env bash
# install.sh — WS Skim install / update for Linux (and macOS, untested).
#
# The Linux installer (ws-skim-linux-install.sh) runs this for you.  From a
# git checkout, run it from inside the tree:
#
#     git clone https://github.com/wa1hco/WS-Skim.git ws-skim
#     cd ws-skim
#     ./scripts/install.sh
#
# Re-runnable: existing venv is reused, requirements re-resolved.
# Sets up:
#   - .venv/ — Python virtual environment with pinned deps
#   - jt9 discovery verified
#   - scripts/run.sh ready to launch
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

# Find a Python WS Skim supports.  The range comes from pyproject.toml
# requires-python (a line like requires-python = ">=3.10,<3.13"); prefer
# the newest supported version.  3.13 and newer are refused: numpy==1.26.4
# (pinned because UHD's bindings are built against it) has official wheels
# only through 3.12, and Python 3.14 is also unsafe with that numpy
# (it silently overwrites arrays in place — "temporary elision" trusts a
# reference count that 3.14 no longer keeps the same way).  Seen on a 3.14
# box as FT8 audio scrambled before jt9 read it: 0 decodes where the same
# IQ decodes 50 stations.  If no supported Python is installed, stop and
# tell the operator how to get one; do not fetch one automatically.
_req="$(sed -n 's/^requires-python *= *"\(.*\)"/\1/p' "$REPO_DIR/pyproject.toml" | head -n 1)"
PY_MIN_MINOR="$(printf '%s\n' "$_req" | sed -n 's/^>=3\.\([0-9][0-9]*\),<3\.[0-9][0-9]*$/\1/p')"
PY_EXCL_MINOR="$(printf '%s\n' "$_req" | sed -n 's/^>=3\.[0-9][0-9]*,<3\.\([0-9][0-9]*\)$/\1/p')"
if [ -z "$PY_MIN_MINOR" ] || [ -z "$PY_EXCL_MINOR" ]; then
    echo "ERROR: could not read requires-python from pyproject.toml." >&2
    exit 1
fi
PY_MAX_MINOR=$((PY_EXCL_MINOR - 1))
if [ "$PY_MAX_MINOR" -lt "$PY_MIN_MINOR" ]; then
    echo "ERROR: requires-python range is empty." >&2
    exit 1
fi
# "3.10, 3.11 or 3.12" for messages, from the same range.
PY_SUPPORTED_LIST=""
_m="$PY_MIN_MINOR"
while [ "$_m" -le "$PY_MAX_MINOR" ]; do
    if [ -z "$PY_SUPPORTED_LIST" ]; then
        PY_SUPPORTED_LIST="3.$_m"
    elif [ "$_m" -eq "$PY_MAX_MINOR" ]; then
        PY_SUPPORTED_LIST="$PY_SUPPORTED_LIST or 3.$_m"
    else
        PY_SUPPORTED_LIST="$PY_SUPPORTED_LIST, 3.$_m"
    fi
    _m=$((_m + 1))
done
py_ok() {  # $1 = python command; true if it exists and is in the supported range
    command -v "$1" >/dev/null 2>&1 &&
        "$1" -c "import sys; sys.exit(0 if (3, $PY_MIN_MINOR) <= sys.version_info[:2] <= (3, $PY_MAX_MINOR) else 1)" 2>/dev/null
}
PYTHON_CMD="${WS_SKIM_PYTHON:-${MAP144_PYTHON:-}}"
if [ -n "${MAP144_PYTHON:-}" ] && [ -z "${WS_SKIM_PYTHON:-}" ]; then
    echo "WARNING: MAP144_PYTHON is deprecated; use WS_SKIM_PYTHON. The old name will be removed in the first release after 2027-03-01, or v0.2.0, whichever comes first." >&2
fi
if [ -n "$PYTHON_CMD" ]; then
    if ! py_ok "$PYTHON_CMD"; then
        echo "ERROR: WS_SKIM_PYTHON='$PYTHON_CMD' is not Python 3.$PY_MIN_MINOR-3.$PY_MAX_MINOR." >&2
        exit 1
    fi
else
    _m="$PY_MAX_MINOR"
    while [ "$_m" -ge "$PY_MIN_MINOR" ]; do
        if py_ok "python3.$_m"; then PYTHON_CMD="python3.$_m"; break; fi
        _m=$((_m - 1))
    done
    if [ -z "$PYTHON_CMD" ] && py_ok python3; then PYTHON_CMD=python3; fi
fi
if [ -z "$PYTHON_CMD" ]; then
    echo "ERROR: WS Skim needs Python 3.$PY_MAX_MINOR or older ($PY_SUPPORTED_LIST)." >&2
    echo "  On Ubuntu or Debian, install the python3.$PY_MAX_MINOR package (and python3.$PY_MAX_MINOR-venv)." >&2
    echo "  If your release does not ship Python 3.$PY_MAX_MINOR, use the deadsnakes package," >&2
    echo "  or install Python 3.$PY_MAX_MINOR with uv.  Then run the installer again." >&2
    exit 1
fi
"$PYTHON_CMD" -c 'import sys; print("Python %d.%d.%d OK" % sys.version_info[:3])'

# An existing venv on an unsupported Python (e.g. 3.13 or 3.14 from an earlier
# install) is rebuilt; the old one is kept beside it until the next update.
if [ -x "$REPO_DIR/.venv/bin/python" ] && ! py_ok "$REPO_DIR/.venv/bin/python"; then
    echo "Rebuilding the WS Skim environment on a supported Python ..."
    rm -rf "$REPO_DIR/.venv.old"
    mv "$REPO_DIR/.venv" "$REPO_DIR/.venv.old"
fi

# Debian/Ubuntu ship python3 without venv/ensurepip; catch that here with a
# clear fix instead of a confusing "ensurepip is not available" traceback.
if [ ! -d "$REPO_DIR/.venv" ] && ! "$PYTHON_CMD" -c 'import ensurepip, venv' >/dev/null 2>&1; then
    PYVER="$("$PYTHON_CMD" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    echo "ERROR: Python's venv module is missing." >&2
    echo "  On Ubuntu/Debian:  sudo apt install python3-venv python${PYVER}-venv" >&2
    echo "  Then run the installer again." >&2
    exit 1
fi

# Create venv if missing.  Idempotent: re-runs reuse the existing one.
#
# --system-site-packages is REQUIRED for the USRP/B210 source: the UHD Python
# bindings ship only as a system package (apt python3-uhd, in
# /usr/lib/python3/dist-packages/uhd) and have no pip wheel.  A plain isolated
# venv cannot see them, so map144 reports "UHD Python package not found" even
# though it's installed.  Exposing system site-packages lets the venv import
# uhd while pip-installed deps (numpy<2 etc.) still shadow their system copies.
if [ ! -d "$REPO_DIR/.venv" ]; then
    echo "Creating venv at $REPO_DIR/.venv (with --system-site-packages for UHD) ..."
    "$PYTHON_CMD" -m venv --system-site-packages "$REPO_DIR/.venv"
elif ! grep -q "include-system-site-packages = true" "$REPO_DIR/.venv/pyvenv.cfg" 2>/dev/null; then
    # Existing venv predates this requirement — flip it on in place so UHD
    # becomes visible without a full rebuild.
    echo "Enabling system-site-packages on existing venv (for UHD) ..."
    sed -i 's/include-system-site-packages = false/include-system-site-packages = true/' \
        "$REPO_DIR/.venv/pyvenv.cfg"
fi

# Use the venv's python directly — avoids needing to source activate.
VENV_PY="$REPO_DIR/.venv/bin/python"

echo "Upgrading pip ..."
"$VENV_PY" -m pip install --upgrade pip

echo "Installing requirements ..."
"$VENV_PY" -m pip install -r requirements.txt

# ── GPU extras (CuPy + NVIDIA CUDA libraries → TFMF GPU path) ─────────────
# Installed automatically on a computer with an NVIDIA graphics card and its
# driver, with nothing for the operator to answer; computers without one skip
# this quietly and WS Skim runs on the CPU.  It runs on every install and
# update (the venv is kept across updates), so the GPU packages are put back
# if they are missing and brought up to date with requirements-gpu.txt: GPU
# support survives upgrading to a new release.
# Developer overrides (the Linux installer and CI never need them):
#   ./scripts/install.sh --gpu   or   WS_SKIM_GPU=1  force the GPU step
#   WS_SKIM_GPU=0                                     skip it
has_nvidia_driver() {
    # nvidia-smi only works when the driver is installed and loaded.
    if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L 2>/dev/null | grep '^GPU ' >/dev/null; then
        return 0
    fi
    [ -e /proc/driver/nvidia/version ]
}
has_nvidia_card() {
    command -v lspci >/dev/null 2>&1 \
        && lspci 2>/dev/null | grep -iE 'vga|3d|display' | grep -i nvidia >/dev/null
}
if [ -n "${MAP144_GPU:-}" ] && [ -z "${WS_SKIM_GPU:-}" ]; then
    echo "WARNING: MAP144_GPU is deprecated; use WS_SKIM_GPU. The old name will be removed in the first release after 2027-03-01, or v0.2.0, whichever comes first." >&2
fi
WS_SKIM_GPU="${WS_SKIM_GPU:-${MAP144_GPU:-}}"
if [ -n "${WS_SKIM_GPU:-}" ]; then
    WANT_GPU="$WS_SKIM_GPU"
else
    WANT_GPU=0
    for arg in "$@"; do [ "$arg" = "--gpu" ] && WANT_GPU=1; done
    if [ "$WANT_GPU" = "0" ]; then
        if has_nvidia_driver; then
            WANT_GPU=1
            echo "NVIDIA graphics card found: setting up GPU acceleration ..."
        elif has_nvidia_card; then
            echo "An NVIDIA graphics card was found, but its driver is not installed."
            echo "WS Skim will use the CPU. To use the GPU, install the NVIDIA driver"
            echo "(driver 570 or newer for RTX 50 cards), then run this installer again."
        fi
    fi
fi
if [ "$WANT_GPU" = "1" ]; then
    # Optional, so pip's output goes to a log instead of the terminal: a
    # missing CuPy wheel (e.g. none yet for this Python) is not an install
    # failure and its ERROR lines read like one.
    GPU_LOG_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/ws-skim/logs"
    GPU_LOG="$GPU_LOG_DIR/install-gpu.log"
    mkdir -p "$GPU_LOG_DIR" 2>/dev/null || GPU_LOG=/dev/null   # never fatal under set -e
    echo "Installing the GPU packages (CuPy and NVIDIA's CUDA libraries, a few hundred MB) ..."
    if "$VENV_PY" -m pip install -r requirements-gpu.txt >"$GPU_LOG" 2>&1; then
        # Try the GPU for real, so the operator knows now whether it will be used.
        GPU_TIMEOUT=""
        if command -v timeout >/dev/null 2>&1; then GPU_TIMEOUT="timeout 180"; fi
        if GPU_MSG="$($GPU_TIMEOUT "$VENV_PY" -c 'import sys; from ws_skim.cuda_preload import gpu_self_test; ok, msg = gpu_self_test(); print(msg); sys.exit(0 if ok else 1)' 2>>"$GPU_LOG")"; then
            echo "GPU acceleration is ready: $GPU_MSG."
        else
            echo "Note: GPU acceleration is not available on this computer, so WS Skim"
            echo "      will use the CPU instead. Everything else is installed."
            echo "      Reason: ${GPU_MSG:-the GPU test did not finish}"
            [ "$GPU_LOG" = /dev/null ] || echo "      (Details: $GPU_LOG)"
        fi
    else
        echo "Note: GPU acceleration is not available on this computer, so WS Skim"
        echo "      will use the CPU instead. Everything else is installed."
        [ "$GPU_LOG" = /dev/null ] || echo "      (Details: $GPU_LOG)"
    fi
fi

# Let Skimmer Manager find WS Skim: write its manifest with this install's
# launcher.  A manifest someone edited by hand is left alone.
SKIM_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/wa1hco/skimmers.d"
SKIM_MANIFEST="$SKIM_DIR/ws-skim.json"
SKIM_TEMPLATE="$REPO_DIR/docs/skimmers.d/ws-skim.json.template"
if [ -f "$SKIM_TEMPLATE" ]; then
    if [ -f "$SKIM_MANIFEST" ] && ! grep -q '"installed_by": "ws-skim"' "$SKIM_MANIFEST"; then
        echo "Skimmer Manager manifest $SKIM_MANIFEST already exists; left unchanged."
    else
        mkdir -p "$SKIM_DIR"
        "$VENV_PY" - "$SKIM_TEMPLATE" "$SKIM_MANIFEST" "$REPO_DIR/scripts/run.sh" <<'PY'
import json, sys
src, dst, launcher = sys.argv[1:4]
with open(src, encoding="utf-8") as f:
    m = json.load(f)
m.pop("template", None)
m["description"] = "Wideband skimmer for WSJT-X modes (FT8, FT4, MSK144)."
m["command"][0] = launcher
m["installed_by"] = "ws-skim"
with open(dst, "w", encoding="utf-8") as f:
    json.dump(m, f, indent=2)
    f.write("\n")
PY
        echo "Skimmer Manager manifest: $SKIM_MANIFEST"
    fi
fi

# Verify jt9 discovery.  Don't hard-fail — the operator can install
# WSJT-X afterwards (or, from a checkout, set WS_SKIM_JT9); a warning is enough.
echo "Verifying jt9 discovery ..."
JT9_PATH="$("$VENV_PY" -c 'from ws_skim.decode.msk144_detection import find_jt9; p = find_jt9(); print(p if p else "")')"
if [ -z "$JT9_PATH" ]; then
    echo "WARNING: jt9 not found.  Install WSJT-X (https://wsjt.sourceforge.io/)," >&2
    echo "         which provides jt9, then start WS Skim again." >&2
else
    echo "jt9: $JT9_PATH"
fi

# Resolve the installed version from the package itself — single source
# of truth, no risk of the install banner drifting from what the app
# actually reports.
WS_SKIM_VERSION="$("$VENV_PY" -c 'from ws_skim.buildinfo import version_string; print(version_string())' 2>/dev/null || echo '???')"

cat <<EOF

WS Skim v$WS_SKIM_VERSION ready.

To run:
    ./scripts/run.sh

Or directly:
    $VENV_PY ws_skim.py

The first launch may take ~10 s while numba JIT-compiles its hot paths.
EOF
