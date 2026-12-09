#!/usr/bin/env bash
#
# setup-adsb.sh — wire an RTL-SDR + dump1090 ADS-B receiver into the datalogger.
#
# Run as root from a checkout of this repo, with the dongle plugged in:
#   sudo scripts/setup-adsb.sh [GAIN]
#
# It blacklists the kernel DVB driver (so dump1090 can claim the dongle),
# installs two systemd units — dump1090 (decoder, writes aircraft.json to a
# tmpfs) and dump1090-json (a localhost HTTP server on :8081) — and flips the
# `adsb:` block in /etc/flightdeck-pi/config.yaml to enabled on :8081. ADS-B is
# display-only (ADR-0007): nothing here touches the recording path. Re-running is
# safe. GAIN defaults to -10 (automatic).
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run as root (sudo scripts/setup-adsb.sh)" >&2
  exit 1
fi

GAIN="${1:--10}"
# The gain is pasted into a systemd unit, so accept only a number (e.g. -10, 49.6).
if ! [[ "$GAIN" =~ ^-?[0-9]+(\.[0-9]+)?$ ]]; then
  echo "error: GAIN must be a number (e.g. 49.6, or -10 for automatic), got '$GAIN'" >&2
  exit 1
fi
INSTALL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CONFIG_FILE=/etc/flightdeck-pi/config.yaml
BLACKLIST=/etc/modprobe.d/blacklist-rtl-sdr.conf
DUMP_UNIT=/etc/systemd/system/dump1090.service
JSON_UNIT=/etc/systemd/system/dump1090-json.service

# --- 1. Find a dump1090 binary (or install one). --------------------------- #
DUMP1090=""
for c in dump1090-fa dump1090 dump1090-mutability; do
  if command -v "$c" >/dev/null 2>&1; then DUMP1090="$(command -v "$c")"; break; fi
done
if [ -z "$DUMP1090" ]; then
  echo "==> dump1090 not found; trying apt-get (needs network)"
  apt-get update -qq || true
  apt-get install -y dump1090-fa || apt-get install -y dump1090-mutability || true
  for c in dump1090-fa dump1090 dump1090-mutability; do
    if command -v "$c" >/dev/null 2>&1; then DUMP1090="$(command -v "$c")"; break; fi
  done
fi
if [ -z "$DUMP1090" ]; then
  echo "ERROR: no dump1090 binary and apt could not install one." >&2
  echo "Install FlightAware's dump1090-fa (https://flightaware.com/adsb/piaware/install)" >&2
  echo "or build dump1090 from source, then re-run this script." >&2
  exit 1
fi
echo "==> Using dump1090 at $DUMP1090 (gain $GAIN)"

PYTHON="$(command -v python3)"

# --- 2. Blacklist the kernel DVB driver so dump1090 can open the dongle. ---- #
echo "==> Installing RTL-SDR DVB blacklist at $BLACKLIST"
cp "$INSTALL_DIR/deploy/blacklist-rtl-sdr.conf" "$BLACKLIST"
# Unload it now so no reboot is needed (best-effort; ignore if not loaded/busy).
modprobe -r dvb_usb_rtl28xxu 2>/dev/null || true

# --- 3. Install the two systemd units from templates. ---------------------- #
echo "==> Installing systemd units (dump1090, dump1090-json)"
sed -e "s|__DUMP1090__|$DUMP1090|g" -e "s|__GAIN__|$GAIN|g" \
    "$INSTALL_DIR/deploy/dump1090.service" > "$DUMP_UNIT"
sed -e "s|__PYTHON__|$PYTHON|g" \
    "$INSTALL_DIR/deploy/dump1090-json.service" > "$JSON_UNIT"
systemctl daemon-reload
systemctl enable --now dump1090.service
systemctl enable --now dump1090-json.service

# --- 4. Enable ADS-B in the datalogger config (comment-preserving). -------- #
if [ -f "$CONFIG_FILE" ]; then
  echo "==> Enabling ADS-B in $CONFIG_FILE"
  cp "$CONFIG_FILE" "$CONFIG_FILE.bak"
  if grep -qE '^adsb:' "$CONFIG_FILE"; then
    # Flip enabled/port ONLY inside the adsb: block, leaving comments intact.
    awk '
      /^adsb:/ {inblk=1}
      inblk && /^[^[:space:]#]/ && !/^adsb:/ {inblk=0}
      inblk && /^[[:space:]]*enabled:/ {sub(/enabled:.*/, "enabled: true")}
      inblk && /^[[:space:]]*port:/ {sub(/port:.*/, "port: 8081")}
      {print}
    ' "$CONFIG_FILE.bak" > "$CONFIG_FILE"
  else
    cat >> "$CONFIG_FILE" <<'YAML'

adsb:
  enabled: true
  host: 127.0.0.1
  port: 8081
  path: /data/aircraft.json
YAML
  fi
  # Pick up the new config if the datalogger is already running.
  systemctl try-restart flightdeck-pi.service 2>/dev/null || true
else
  echo "    $CONFIG_FILE not found — run scripts/install.sh first, then re-run this."
fi

# --- 5. Verify the feed the datalogger will poll. -------------------------- #
echo "==> Verifying http://127.0.0.1:8081/data/aircraft.json"
ok=0
for _ in $(seq 1 15); do
  if "$PYTHON" - <<'PY'
import sys, json, urllib.request
try:
    with urllib.request.urlopen("http://127.0.0.1:8081/data/aircraft.json", timeout=2) as r:
        d = json.load(r)
    n = len(d.get("aircraft", []))
    pos = sum(1 for a in d.get("aircraft", []) if a.get("lat") is not None)
    print(f"    feed OK: {n} aircraft tracked, {pos} with a position")
    sys.exit(0)
except Exception as e:
    sys.exit(1)
PY
  then ok=1; break; fi
  sleep 1
done

if [ "$ok" -ne 1 ]; then
  echo "    WARNING: no feed yet. Check: journalctl -u dump1090 -e" >&2
  echo "    (the dongle needs an antenna; indoor reception can take a while)" >&2
fi

cat <<EOF

ADS-B wired. Useful commands:
  systemctl status dump1090 dump1090-json
  journalctl -u dump1090 -f
  curl -s http://127.0.0.1:8081/data/aircraft.json | head
The datalogger Status tab shows the ADS-B box + map traffic once aircraft are received.
EOF
