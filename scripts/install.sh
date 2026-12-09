#!/usr/bin/env bash
#
# install.sh — install FlightDeck Pi as a systemd service on a Raspberry Pi.
#
# Run as root from a checkout of this repo (needs internet once, for pip):
#   sudo scripts/install.sh
#
# It:
#   - creates the `flightdeck` system user (groups dialout + plugdev) that the
#     service runs as; it never runs as root,
#   - copies the code to /opt/flightdeck-pi, owned by root (the service can't
#     modify its own code), and creates a virtualenv there,
#   - creates the data dir /var/lib/flightdeck-pi (owned by flightdeck; on an
#     upgrade from a root-run version, existing files are handed over too),
#   - on an upgrade from an install in another directory, copies its pre-tiled
#     charts and basemap tiles across (never overwriting what's already there),
#   - writes /etc/flightdeck-pi/config.yaml from the example, mode 0640
#     root:flightdeck (the service can read it, not change it),
#   - installs and enables the sandboxed systemd unit.
# Re-running is safe; an existing config.yaml is never overwritten.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run as root (sudo scripts/install.sh)" >&2
  exit 1
fi

SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"
INSTALL_DIR=/opt/flightdeck-pi
VENV="$INSTALL_DIR/.venv"
EXEC="$VENV/bin/flightdeck-pi"
SERVICE_USER=flightdeck

CONFIG_DIR=/etc/flightdeck-pi
CONFIG_FILE="$CONFIG_DIR/config.yaml"
DATA_DIR=/var/lib/flightdeck-pi
UNIT=/etc/systemd/system/flightdeck-pi.service
STATIC_SUBDIR=flightdeck_pi/web/static
CHARTS_DIR="$INSTALL_DIR/$STATIC_SUBDIR/charts"

# An upgrade replaces the unit below; note where the old one ran from first.
# Older versions ran from the checkout itself (e.g. /home/pi/flightdeck-pi).
OLD_DIR=""
if [ -f "$UNIT" ]; then
  OLD_EXEC="$(sed -n 's/^ExecStart=\([^ ]*\).*/\1/p' "$UNIT" | head -n 1)"
  case "$OLD_EXEC" in
    */.venv/bin/*) OLD_DIR="${OLD_EXEC%%/.venv/bin/*}" ;;
  esac
  if [ "$OLD_DIR" = "$INSTALL_DIR" ] || [ ! -d "$OLD_DIR/$STATIC_SUBDIR" ]; then
    OLD_DIR=""
  fi
fi

echo "==> Creating service user '$SERVICE_USER'"
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --user-group --no-create-home --home-dir "$DATA_DIR" \
    --shell /usr/sbin/nologin "$SERVICE_USER"
fi
# dialout: the GNSS receiver and IMU serial ports. plugdev: USB devices.
for group in dialout plugdev; do
  if getent group "$group" >/dev/null; then usermod -aG "$group" "$SERVICE_USER"; fi
done

echo "==> Copying the code to $INSTALL_DIR"
install -d -m 0755 "$INSTALL_DIR"
if [ "$SRC_DIR" != "$INSTALL_DIR" ]; then
  # tar instead of rsync (not on every image). Additive: charts/tiles already
  # in place are kept.
  tar -C "$SRC_DIR" --exclude=./.venv --exclude=./.git --exclude=./node_modules --exclude='*/__pycache__' -cf - . \
    | tar -C "$INSTALL_DIR" -xf -
fi
# Charts and basemap tiles are gitignored, so a fresh copy of the repo has none.
# Bring them over from the install being replaced. GNU tar's --skip-old-files
# keeps anything already here (cp -n's exit status differs between versions).
if [ -n "$OLD_DIR" ]; then
  for asset in charts tiles; do
    if [ -d "$OLD_DIR/$STATIC_SUBDIR/$asset" ]; then
      echo "    copying $asset from the previous install in $OLD_DIR"
      install -d -m 0755 "$INSTALL_DIR/$STATIC_SUBDIR/$asset"
      tar -C "$OLD_DIR/$STATIC_SUBDIR/$asset" -cf - . \
        | tar -C "$INSTALL_DIR/$STATIC_SUBDIR/$asset" --skip-old-files -xf -
    fi
  done
fi
chown -R root:root "$INSTALL_DIR"
chmod -R go-w "$INSTALL_DIR"

echo "==> Creating the virtualenv"
python3 -m venv "$VENV"
"$VENV/bin/pip" install --upgrade pip
"$VENV/bin/pip" install "$INSTALL_DIR"
# Serve the package straight from $INSTALL_DIR (like update.sh), so charts and
# tiles dropped into $INSTALL_DIR/flightdeck_pi/web/static/ are live.
SITE="$("$VENV/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
rm -rf "$SITE"/flightdeck_pi "$SITE"/flightdeck_pi-*.dist-info
echo "$INSTALL_DIR" > "$SITE/flightdeck_pi.pth"
"$VENV/bin/python" -m compileall -q "$INSTALL_DIR/flightdeck_pi" || true

echo "==> Creating data, charts and config directories"
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0750 "$DATA_DIR" "$DATA_DIR/logs"
# Versions before the non-root service wrote these files as root (state.json,
# flight plans, recordings); hand them all to the service user.
chown -R "$SERVICE_USER:$SERVICE_USER" "$DATA_DIR"
# The UI can delete a pre-tiled chart, so the service owns this one folder.
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0755 "$CHARTS_DIR"
chown -R "$SERVICE_USER:$SERVICE_USER" "$CHARTS_DIR"
install -d -m 0755 "$CONFIG_DIR"
if [ ! -f "$CONFIG_FILE" ]; then
  install -m 0640 -o root -g "$SERVICE_USER" "$INSTALL_DIR/config/config.example.yaml" "$CONFIG_FILE"
  echo "    wrote $CONFIG_FILE (edit it to taste)"
else
  chown root:"$SERVICE_USER" "$CONFIG_FILE"
  chmod 0640 "$CONFIG_FILE"
  echo "    keeping existing $CONFIG_FILE"
fi

echo "==> Installing systemd unit"
sed -e "s|__INSTALL_DIR__|$INSTALL_DIR|g" \
    -e "s|__EXEC__|$EXEC|g" \
    "$INSTALL_DIR/deploy/flightdeck-pi.service" > "$UNIT"
systemctl daemon-reload
systemctl enable flightdeck-pi.service

cat <<EOF

Installed to $INSTALL_DIR (service user: $SERVICE_USER). Next steps:
  1. Bring up the WiFi access point:   sudo $INSTALL_DIR/scripts/setup-hotspot.sh
  2. Fetch the basemap tiles:          see docs/20-deployment.md section 5
  3. Start the service:                sudo systemctl restart flightdeck-pi
     (restart, so an upgrade replaces the process still running the old version)
  4. Watch the logs:                   journalctl -u flightdeck-pi -f
  5. Open the UI:                      http://192.168.4.1:8080/
Future updates: sudo $INSTALL_DIR/scripts/update.sh /path/to/new/release
EOF
