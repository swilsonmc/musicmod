#!/bin/bash
# Optional: run musicmod as a background service on Linux (systemd), instead
# of keeping a terminal open with `venv/bin/python -m app`.
#
# It installs a systemd *user* service: it runs as you, needs no root, and
# lives in ~/.config/systemd/user/. Re-run this after changing anything in
# deploy/ or moving the project; the installed copies don't update themselves.
#
#   deploy/install-user-services.sh                 start/stop it yourself:
#                                                   systemctl --user start musicmod
#   deploy/install-user-services.sh --at-login      also start it whenever you log in
#   deploy/install-user-services.sh --port 8001     serve on another port
#   deploy/install-user-services.sh --env-file /path/to/.env
#                                                   settings kept outside the repo
#   deploy/install-user-services.sh --control-dir DIR
#                                                   let another program start/stop it
#                                                   by writing "start"/"stop" to DIR/request
#                                                   (see musicmod-control.sh)
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(dirname "$here")"
dest="$HOME/.config/systemd/user"

env_file="${MUSICMOD_ENV_FILE:-$repo/.env}"
port=8000
at_login=0
control_dir=""

while [ $# -gt 0 ]; do
  case "$1" in
    --env-file) env_file="$2"; shift 2 ;;
    --port) port="$2"; shift 2 ;;
    --at-login) at_login=1; shift ;;
    --control-dir) control_dir="$2"; shift 2 ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
done

if [ ! -x "$repo/venv/bin/python" ]; then
  echo "No virtualenv at $repo/venv — run scripts/install.sh first." >&2
  exit 1
fi

# The log goes in the storage folder the settings file names, or the default.
storage="$repo/storage"
if [ -f "$env_file" ]; then
  from_env=$(sed -n 's/^[[:space:]]*STORAGE_ROOT[[:space:]]*=[[:space:]]*//p' "$env_file" | tail -1 | tr -d '"'"'")
  [ -n "$from_env" ] && storage="${from_env/#\~/$HOME}"
fi
log_file="$storage/logs/server.log"
mkdir -p "$dest" "$storage/logs"

if [ "$at_login" = 1 ]; then
  install_comment="# Starts when you log in (installed with --at-login)."
  install_section=$'\n[Install]\nWantedBy=default.target'
else
  install_comment="# No [Install] section on purpose: never starts by itself, only when asked
# (systemctl --user start musicmod, or a request file — see --control-dir)."
  install_section=""
fi

fill() {
  local out="$1" in="$2"
  # awk, not sed: values may contain characters that are special to sed.
  REPO="$repo" ENV_FILE="$env_file" PORT="$port" LOG_FILE="$log_file" CONTROL_DIR="$control_dir" \
  INSTALL_COMMENT="$install_comment" INSTALL_SECTION="$install_section" \
  awk 'BEGIN { split("REPO ENV_FILE PORT LOG_FILE CONTROL_DIR INSTALL_COMMENT INSTALL_SECTION", keys, " ") }
  {
    for (i in keys) {
      k = keys[i]; v = ENVIRON[k]
      gsub(/\\/, "\\\\", v); gsub(/&/, "\\\\&", v)   # literal in gsub replacement
      gsub("@" k "@", v)
    }
    print
  }' "$in" > "$out"
}

fill "$dest/musicmod.service" "$here/musicmod.service.in"

if [ -n "$control_dir" ]; then
  mkdir -p "$control_dir"
  # Group-writable, so the other program (e.g. a web server's user, if it
  # shares a group with you) can write requests into it.
  chmod 2775 "$control_dir"
  fill "$dest/musicmod-control.service" "$here/musicmod-control.service.in"
  fill "$dest/musicmod-control.path" "$here/musicmod-control.path.in"
fi

systemctl --user daemon-reload
if [ "$at_login" = 1 ]; then
  systemctl --user enable musicmod.service
else
  systemctl --user disable musicmod.service >/dev/null 2>&1 || true
fi
if [ -n "$control_dir" ]; then
  systemctl --user enable --now musicmod-control.path
fi

echo "Installed ~/.config/systemd/user/musicmod.service"
if [ -f "$env_file" ]; then
  echo "  settings file: $env_file"
else
  echo "  settings file: $env_file (not there yet, so the defaults are used)"
fi
echo "  log:           $log_file"
echo "Start it:  systemctl --user start musicmod     then open http://127.0.0.1:$port/"
echo "Stop it:   systemctl --user stop musicmod"
