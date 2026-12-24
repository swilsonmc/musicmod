#!/bin/bash
# Lets a program that runs as a different user (on the maintainer's machine,
# a PHP dashboard running as www-data) start or stop this user's musicmod
# service: it writes "start" or "stop" into a file, and this script, run by
# musicmod-control.path as the owning user, acts on it.
# Usage: musicmod-control.sh /path/to/control/request
set -euo pipefail

REQUEST=${1:?usage: musicmod-control.sh /path/to/request}

[ -f "$REQUEST" ] || exit 0
action=$(tr -d '[:space:]' < "$REQUEST")
rm -f "$REQUEST"

case "$action" in
  start|stop) systemctl --user "$action" musicmod.service ;;
  *) echo "ignoring unknown request: $action" >&2 ;;
esac
