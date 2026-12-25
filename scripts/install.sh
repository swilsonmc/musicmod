#!/usr/bin/env bash
# One-time setup for musicmod. Run it from the project folder:
#
#   ./scripts/install.sh          # CPU only (works on any computer)
#   ./scripts/install.sh --gpu    # NVIDIA graphics card with CUDA (Linux/Windows WSL)
#
# What it does, all inside this folder (nothing system-wide, no root):
#   1. checks Python 3.10+, ffmpeg and a C compiler are installed
#   2. creates a Python virtual environment in ./venv
#   3. installs PyTorch (the CPU build unless --gpu: the default build drags
#      in ~5 GB of NVIDIA libraries that are useless without an NVIDIA card)
#   4. installs everything in requirements.txt, then basic-pitch
#   5. checks the main pieces import
# Safe to re-run: it upgrades what's there.
set -euo pipefail
cd "$(dirname "$0")/.."

gpu=0
for arg in "$@"; do
  case "$arg" in
    --gpu) gpu=1 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
fail() { printf '\n\033[31mSetup stopped: %s\033[0m\n' "$*" >&2; exit 1; }

# --- 1. what has to be on the computer already --------------------------------
PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null || fail "Python 3 isn't installed. Install Python 3.10 or newer (3.12 is what musicmod is tested on), then re-run."
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
  || fail "$("$PY" --version) is too old; musicmod needs Python 3.10 or newer. Set PYTHON=/path/to/python3.12 to use another one."
"$PY" -c 'import venv, ensurepip' 2>/dev/null \
  || fail "Python's venv module is missing. On Debian/Ubuntu: sudo apt install python3-venv"

if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
  hint="install ffmpeg from https://ffmpeg.org/download.html"
  command -v apt-get >/dev/null && hint="sudo apt install ffmpeg"
  command -v dnf >/dev/null && hint="sudo dnf install ffmpeg"
  command -v pacman >/dev/null && hint="sudo pacman -S ffmpeg"
  command -v brew >/dev/null && hint="brew install ffmpeg"
  fail "ffmpeg isn't installed (musicmod uses it to read audio and video files). Install it with:  $hint"
fi

# One dependency (diffq, used by the separation library) has no ready-built
# package and is compiled during install: that needs a C compiler and
# Python's header files, which many desktops don't have by default.
py_headers=$("$PY" -c 'import os, sysconfig; print(os.path.exists(os.path.join(sysconfig.get_paths()["include"], "Python.h")))')
if ! command -v cc >/dev/null || [ "$py_headers" != True ]; then
  pyver=$("$PY" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
  hint="install a C compiler and the development headers for Python $pyver"
  command -v apt-get >/dev/null && hint="sudo apt install build-essential python${pyver}-dev"
  command -v dnf >/dev/null && hint="sudo dnf install gcc python3-devel"
  command -v pacman >/dev/null && hint="sudo pacman -S base-devel"
  [ "$(uname -s)" = "Darwin" ] && hint="xcode-select --install"
  fail "a C compiler and Python's header files are needed to build one dependency. Install them with:  $hint"
fi
# Standalone Pythons (python-build-standalone, which is also what
# `uv python install` gives you) were built with clang and ask for it by
# name. Where clang isn't installed, build with the system's own compiler.
py_cc=$("$PY" -c 'import sysconfig; print((sysconfig.get_config_var("CC") or "cc").split()[0])')
if [ -z "${CC:-}" ] && ! command -v "$py_cc" >/dev/null; then
  export CC=cc LDSHARED="cc -pthread -shared"
  command -v c++ >/dev/null && export CXX=c++
fi

# --- 2. the virtual environment -----------------------------------------------------
if [ ! -x venv/bin/python ]; then
  say "Creating the virtual environment in ./venv"
  "$PY" -m venv venv
fi
VPY=venv/bin/python
"$VPY" -m pip install --quiet --upgrade pip wheel

# --- 3. PyTorch ---------------------------------------------------------------------------
if [ "$gpu" = 1 ]; then
  say "Installing PyTorch with NVIDIA CUDA support (large download)"
  "$VPY" -m pip install torch torchvision
elif [ "$(uname -s)" = "Darwin" ]; then
  say "Installing PyTorch (macOS build)"
  "$VPY" -m pip install torch torchvision
else
  say "Installing PyTorch, CPU-only build"
  "$VPY" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
fi

# --- 4. everything else -----------------------------------------------------------------
say "Installing musicmod's Python packages"
"$VPY" -m pip install -r requirements.txt
# --no-deps on purpose; see the note in requirements.txt.
"$VPY" -m pip install --no-deps "basic-pitch==0.4.0"

# --- 5. check ------------------------------------------------------------------------------
say "Checking the installation"
"$VPY" - <<'EOF'
import importlib
for name in ("torch", "audio_separator", "basic_pitch", "librosa", "fastapi", "app.main"):
    importlib.import_module(name)
import torch
device = "NVIDIA GPU" if torch.cuda.is_available() else (
    "Apple GPU" if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available() else "CPU")
print(f"All parts import. Separation will run on: {device}")
EOF

cat <<EOF

Setup finished. To start musicmod:

    venv/bin/python -m app

then open http://127.0.0.1:8000/ in your browser and upload a song.

The first separation downloads the AI models (about 3 GB) into
storage/models/, once. Settings (where files go, which models, MySQL instead
of SQLite) are optional: see .env.example. To run it as a background service
on Linux instead of in a terminal: deploy/install-user-services.sh
EOF
