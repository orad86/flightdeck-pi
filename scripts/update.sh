#!/usr/bin/env bash
#
# update.sh — update FlightDeck Pi from a copied folder, fully OFFLINE.
#
# The Pi needs no internet for an update: the Python dependencies never change
# between releases (they are pinned and already installed in the venv), so only
# the source code + bundled assets (charts, tiles) need to be put in place.
#
# This script makes the new source live by pointing the venv at THIS folder via
# a `.pth` link (a manual "editable" install) and restarting the service. No
# build tools are involved — important because Python 3.12+ venvs ship no
# `setuptools`, so a normal `pip install` of a source tree fails offline.
# Charts under `web/static/charts/` are then served straight from the folder.
#
# Usage (run as root, FROM the install directory, /opt/flightdeck-pi):
#   sudo /opt/flightdeck-pi/scripts/update.sh [SOURCE_DIR]
#
#   SOURCE_DIR  optional. Copy the new release FROM here into the install
#               directory first (e.g. a USB drive or a network share), excluding
#               the venv. Omit it if you have already copied the new files into
#               the install directory yourself.
#
# Examples:
#   sudo scripts/update.sh                                 # files already in place
#   sudo scripts/update.sh /media/pi/USB/flightdeck-pi  # copy from USB, then update
#
# First-time switch from an older (network) install is handled too: the old
# site-packages copy is removed and replaced by the .pth link. Re-running is safe.
set -euo pipefail

if [ "$#" -gt 1 ] || [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  grep '^#' "$0" | sed 's/^# \{0,1\}//'
  exit 0
fi

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run as root (sudo scripts/update.sh)" >&2
  exit 1
fi

INSTALL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$INSTALL_DIR/.venv"
PY="$VENV/bin/python"
SERVICE=flightdeck-pi
SOURCE="${1:-}"

[ -x "$PY" ] || {
  echo "error: no virtualenv at $VENV." >&2
  echo "       Run scripts/install.sh once (with internet) to create it first." >&2
  exit 2
}

echo "==> Stopping $SERVICE (the logger drains the queue on stop)"
systemctl stop "$SERVICE" 2>/dev/null || true

if [ -n "$SOURCE" ]; then
  SRC="$(cd "$SOURCE" && pwd)"
  [ "$SRC" != "$INSTALL_DIR" ] || { echo "error: SOURCE_DIR is the install dir" >&2; exit 2; }
  command -v rsync >/dev/null || { echo "error: rsync not found" >&2; exit 2; }
  echo "==> Copying new release from $SRC (excluding the venv)"
  # Additive (no --delete): bundled charts/tiles already on the Pi are kept even
  # if a given source doesn't carry them.
  rsync -a --human-readable \
    --exclude='.venv' --exclude='.git' --exclude='node_modules' --exclude='__pycache__' --exclude='.mypy_cache' \
    "$SRC"/ "$INSTALL_DIR"/
fi

echo "==> Fixing ownership (code root-owned; charts owned by the service user)"
# rsync -a keeps the source's owner; the service must not be able to change
# its own code. It owns only the charts folder (the UI can delete a chart).
chown -R root:root "$INSTALL_DIR"
chmod -R go-w "$INSTALL_DIR"
CHARTS_DIR="$INSTALL_DIR/flightdeck_pi/web/static/charts"
install -d -m 0755 "$CHARTS_DIR"
chown -R flightdeck:flightdeck "$CHARTS_DIR"

echo "==> Pointing the venv at this folder (offline, no build tools)"
SITE="$("$PY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
rm -rf "$SITE"/flightdeck_pi "$SITE"/flightdeck_pi-*.dist-info  # drop any old installed copy
echo "$INSTALL_DIR" > "$SITE/flightdeck_pi.pth"

echo "==> Byte-compiling (faster first start; best-effort)"
"$PY" -m compileall -q "$INSTALL_DIR/flightdeck_pi" || true

echo "==> Restarting $SERVICE"
systemctl start "$SERVICE"
sleep 2

echo "==> Verifying"
ver="$("$PY" -c 'import flightdeck_pi as g; print(g.__version__)' 2>/dev/null || echo '?')"
src="$("$PY" -c 'import flightdeck_pi as g; print(g.__file__)' 2>/dev/null || echo '?')"
echo "    version: $ver"
echo "    running from: $src"
if systemctl is-active --quiet "$SERVICE"; then
  echo "    service: active"
else
  echo "    service: NOT active — check: journalctl -u $SERVICE -n 50 --no-pager"
fi
echo "Done. Future updates: copy the folder over, then 'sudo scripts/update.sh'."
