#!/usr/bin/env bash
#
# setup-hotspot.sh — turn the Pi's WiFi into an access point with NetworkManager.
#
# Raspberry Pi OS (Bookworm) uses NetworkManager by default. This creates a
# WPA2 access point that hands out DHCP leases (ipv4.method shared) with the Pi
# at 192.168.4.1, where the web UI and NMEA broadcast live. Run as root:
#
#   sudo scripts/setup-hotspot.sh [SSID] [WIFI_INTERFACE]
#
# Defaults: SSID "FlightDeck-Pi", interface "wlan0". The WiFi password is
# always prompted for: it is never taken as an argument (it would land in the
# shell history and in `ps` output) and is passed to NetworkManager on stdin,
# not on nmcli's command line.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run as root (sudo scripts/setup-hotspot.sh)" >&2
  exit 1
fi

if [ "$#" -gt 2 ]; then
  echo "usage: sudo scripts/setup-hotspot.sh [SSID] [WIFI_INTERFACE]  (the password is prompted)" >&2
  exit 1
fi
SSID="${1:-FlightDeck-Pi}"
IFACE="${2:-wlan0}"
GATEWAY=192.168.4.1
PROFILE=gnss-hotspot

read -r -s -p "WiFi password (8-63 chars): " PASSWORD
echo
read -r -s -p "Repeat it: " PASSWORD2
echo
if [ "$PASSWORD" != "$PASSWORD2" ]; then
  echo "The passwords don't match." >&2
  exit 1
fi
if [ "${#PASSWORD}" -lt 8 ] || [ "${#PASSWORD}" -gt 63 ]; then
  echo "The password must be 8 to 63 characters (WPA2)." >&2
  exit 1
fi

echo "==> Replacing any existing '$PROFILE' profile"
nmcli connection delete "$PROFILE" >/dev/null 2>&1 || true

echo "==> Creating access point '$SSID' on $IFACE"
nmcli connection add type wifi ifname "$IFACE" con-name "$PROFILE" \
  autoconnect no ssid "$SSID"
nmcli connection modify "$PROFILE" \
  802-11-wireless.mode ap \
  802-11-wireless.band bg \
  ipv4.method shared \
  ipv4.addresses "$GATEWAY/24"
nmcli connection modify "$PROFILE" wifi-sec.key-mgmt wpa-psk
# Set the key through nmcli's editor on stdin: printf is a shell builtin, so the
# password never appears in any process's arguments.
printf 'set wifi-sec.psk %s\nsave\nquit\n' "$PASSWORD" | nmcli connection edit "$PROFILE" >/dev/null
unset PASSWORD PASSWORD2
# Make sure the key really was stored (the editor reports problems only on its
# own output, which we hide); the value is checked, never printed.
if [ -z "$(nmcli -s -g 802-11-wireless-security.psk connection show "$PROFILE")" ]; then
  echo "error: NetworkManager did not store the WiFi password; profile left without autoconnect." >&2
  exit 1
fi
# Autoconnect is turned on only now: with it on, `nmcli connection edit` would
# stop at a "save anyway?" question and swallow the piped commands.
nmcli connection modify "$PROFILE" connection.autoconnect yes

echo "==> Bringing the access point up"
nmcli connection up "$PROFILE"

echo "Access point '$SSID' is up. Gateway: $GATEWAY"
echo "Join it, then open http://$GATEWAY:8080/ and point nav apps at $GATEWAY:10110."
