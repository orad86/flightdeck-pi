#!/usr/bin/env bash
#
# fetch-tiles.sh — download the offline basemap tiles for your device.
#
# The repo ships NO basemap tiles: the provider's terms don't allow re-sharing
# them (ADR-0037), so each device fetches its own. Run this during provisioning
# (the Pi has internet then): once for a world overview, then for the area you
# operate in, so the Map tab shows real detail offline in the field (ADR-0003).
#
#   scripts/fetch-tiles.sh -180 -85 180 85 0 2          # world overview
#   scripts/fetch-tiles.sh 34.2 29.4 35.9 33.4 3 8      # e.g. Israel to zoom 8
#
# Tiles come from CARTO's free basemaps (light theme, matching the UI). Each
# downloaded tile is VALIDATED — anything that isn't a real PNG (e.g. an HTTP
# error page, a rate-limit body, or a provider "blocked" placeholder) is
# discarded, never saved. Attribution: © OpenStreetMap contributors, © CARTO.
#
# Usage:
#   scripts/fetch-tiles.sh MIN_LON MIN_LAT MAX_LON MAX_LAT MIN_ZOOM MAX_ZOOM
#
# Example (greater Tel Aviv, zoom 9-13):
#   scripts/fetch-tiles.sh 34.6 31.9 35.0 32.2 9 13
#
# Override the source with TILE_URL (must contain {s} {z} {x} {y}); keep regions
# small and be considerate of the tile servers.
#
# TERMS: you are responsible for following the tile provider's terms of use.
# CARTO's free basemaps and OpenStreetMap-based tiles limit bulk downloading
# and redistribution; fetch only what you need for your own device, and do not
# republish the tiles. Set TILE_CONTACT to a way to reach you (an email or a
# URL); it goes in the User-Agent so the provider can contact you, as their
# policies ask.
#
#   TILE_CONTACT=you@example.org scripts/fetch-tiles.sh 34.6 31.9 35.0 32.2 9 13
set -euo pipefail

if [ "$#" -ne 6 ]; then
  grep '^#' "$0" | sed 's/^# \{0,1\}//'   # print the header as help
  exit 1
fi

MIN_LON=$1 MIN_LAT=$2 MAX_LON=$3 MAX_LAT=$4 MIN_ZOOM=$5 MAX_ZOOM=$6
DEST="$(cd "$(dirname "$0")/.." && pwd)/flightdeck_pi/web/static/tiles"
TILE_URL="${TILE_URL:-https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png}"
SUBDOMAINS=(a b c d)
if [ -z "${TILE_CONTACT:-}" ]; then
  echo "error: set TILE_CONTACT to an email or URL where the tile provider can reach you" >&2
  echo "       (see the TERMS note at the top of this script)" >&2
  exit 2
fi
USER_AGENT="flightdeck-pi tile fetch (+${TILE_CONTACT})"
# Known provider "access blocked / usage policy" placeholder images, by md5.
BLOCKED_MD5S="c069a15b2cc2d6b6f527ad09eb93c61a"

md5_of() { md5 -q "$1" 2>/dev/null || md5sum "$1" 2>/dev/null | awk '{print $1}'; }

# A valid tile starts with the PNG signature and is not a known placeholder.
is_valid_tile() {
  local f="$1"
  [ -s "$f" ] || return 1
  # First 8 bytes must be the PNG magic number.
  [ "$(head -c8 "$f" | od -An -tx1 | tr -d ' \n')" = "89504e470d0a1a0a" ] || return 1
  local m
  m="$(md5_of "$f")"
  for bad in $BLOCKED_MD5S; do [ "$m" = "$bad" ] && return 1; done
  return 0
}

tiles=$(python3 - "$MIN_LON" "$MIN_LAT" "$MAX_LON" "$MAX_LAT" "$MIN_ZOOM" "$MAX_ZOOM" <<'PY'
import math, sys

min_lon, min_lat, max_lon, max_lat = map(float, sys.argv[1:5])
min_zoom, max_zoom = int(sys.argv[5]), int(sys.argv[6])


def deg2tile(lon, lat, z):
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
    return x, y


for z in range(min_zoom, max_zoom + 1):
    x0, y0 = deg2tile(min_lon, max_lat, z)  # top-left
    x1, y1 = deg2tile(max_lon, min_lat, z)  # bottom-right
    for x in range(min(x0, x1), max(x0, x1) + 1):
        for y in range(min(y0, y1), max(y0, y1) + 1):
            print(z, x, y)
PY
)

ok=0 bad=0
while read -r z x y; do
  [ -z "$z" ] && continue
  out="$DEST/$z/$x/$y.png"
  [ -f "$out" ] && { ok=$((ok + 1)); continue; }   # already have it
  mkdir -p "$DEST/$z/$x"
  s="${SUBDOMAINS[$(( (x + y) % ${#SUBDOMAINS[@]} ))]}"
  url="${TILE_URL//\{s\}/$s}"; url="${url//\{z\}/$z}"; url="${url//\{x\}/$x}"; url="${url//\{y\}/$y}"
  tmp="$out.part"
  if curl -sSL --max-time 30 -A "$USER_AGENT" -o "$tmp" "$url" \
       && is_valid_tile "$tmp"; then
    mv "$tmp" "$out"; ok=$((ok + 1))
  else
    rm -f "$tmp"; bad=$((bad + 1)); echo "  skip $z/$x/$y (invalid/blocked response)" >&2
  fi
  sleep 0.1   # be gentle with the tile servers
done <<< "$tiles"

echo "Done: $ok tiles present, $bad skipped, under $DEST"
[ "$bad" -eq 0 ] || echo "Some tiles were rejected (rate-limit or coverage gap); re-run later to fill them."
