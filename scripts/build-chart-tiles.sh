#!/usr/bin/env bash
#
# build-chart-tiles.sh — pre-tile a georeferenced GeoTIFF chart for the Map tab.
#
# Aviation/marine charts are large (~200 MB GeoTIFFs) — far too big to decode in
# a browser. Instead we convert each chart ONCE into the same {z}/{x}/{y}.png
# tiles the app already serves (ADR-0003, ADR-0006). The Pi then serves the
# chart as plain static tiles, fetching only the tiles in view — no GDAL at
# runtime, no client-side decoding.
#
# Run this OFF the Pi (on a workstation with GDAL >= 3.1), then copy the output
# directory onto the Pi under flightdeck_pi/web/static/charts/. The Map tab's
# Basemap manager lists it automatically via GET /api/charts.
#
# Usage:
#   scripts/build-chart-tiles.sh INPUT.tif CHART_ID MIN_ZOOM MAX_ZOOM ["Display name"]
#
# Example:
#   scripts/build-chart-tiles.sh sectional.tif sfo-sectional 8 12 "San Francisco Sectional"
#
# Requires: gdal2tiles.py, gdalinfo, python3 (all from GDAL).
set -euo pipefail

if [ "$#" -lt 4 ]; then
  grep '^#' "$0" | sed 's/^# \{0,1\}//'   # print the header as help
  exit 1
fi

INPUT="$1"
CHART_ID="$2"
MIN_ZOOM="$3"
MAX_ZOOM="$4"
DISPLAY_NAME="${5:-$CHART_ID}"

# Output next to the app's static dir so it is served at /charts/<id>/...
STATIC_DIR="$(cd "$(dirname "$0")/.." && pwd)/flightdeck_pi/web/static"
OUT_DIR="$STATIC_DIR/charts/$CHART_ID"

for tool in gdal2tiles.py gdalinfo python3; do
  command -v "$tool" >/dev/null 2>&1 || { echo "error: '$tool' not found (install GDAL >= 3.1)" >&2; exit 2; }
done
[ -f "$INPUT" ] || { echo "error: input '$INPUT' not found" >&2; exit 2; }

echo "Tiling '$INPUT' -> $OUT_DIR (zoom $MIN_ZOOM-$MAX_ZOOM)…"
mkdir -p "$OUT_DIR"

# Write chart.json FIRST (name + WGS84 bounds + zoom range) that /api/charts
# reads. Reproject the corners to WGS84 (a VRT, no data copied) so this works
# for any georeferenced CRS. Doing this before gdal2tiles keeps it reliable.
VRT="$(mktemp -t chart4326).vrt"
gdalwarp -q -t_srs EPSG:4326 -of VRT "$INPUT" "$VRT"
# Write gdalinfo's JSON to a file (NOT a pipe): the python script is fed on
# stdin via the heredoc, so it must read the geo-info from a file argument.
gdalinfo -json "$VRT" > "$VRT.json"
python3 - "$VRT.json" "$OUT_DIR/chart.json" "$DISPLAY_NAME" "$MIN_ZOOM" "$MAX_ZOOM" <<'PY'
import json, sys

info_path, out_path, name, min_zoom, max_zoom = sys.argv[1:6]
c = json.load(open(info_path))["cornerCoordinates"]
pts = [c["upperLeft"], c["lowerRight"], c["upperRight"], c["lowerLeft"]]
lons = [p[0] for p in pts]
lats = [p[1] for p in pts]
chart = {
    "name": name,
    # Leaflet LatLngBounds order: [[south, west], [north, east]].
    "bounds": [[min(lats), min(lons)], [max(lats), max(lons)]],
    "minZoom": int(min_zoom),
    "maxZoom": int(max_zoom),
}
with open(out_path, "w") as f:
    json.dump(chart, f, indent=2)
print(f"wrote {out_path}: {chart['name']} bounds={chart['bounds']}")
PY
rm -f "$VRT" "$VRT.json"

# Normalise the source for the web (gdal2tiles wants 8-bit RGB/RGBA):
#   * paletted (color-table) charts -> expand to RGBA (gdal2tiles refuses a
#     color table with bilinear resampling);
#   * non-8-bit charts (e.g. a UInt16 grayscale where data is only 0-255) ->
#     convert to Byte, otherwise the values render as near-black 16-bit gray.
# A VRT does both without copying the raster.
INFO="$(gdalinfo "$INPUT" 2>/dev/null)"
SRC="$INPUT"
EXPANDED=""
if grep -q "ColorInterp=Palette" <<<"$INFO"; then
  echo "  expanding palette -> RGBA"
  EXPANDED="$OUT_DIR/.src-norm.vrt"
  gdal_translate -q -expand rgba -of VRT "$INPUT" "$EXPANDED"
  SRC="$EXPANDED"
elif ! grep -q "Type=Byte" <<<"$INFO"; then
  echo "  converting to 8-bit"
  EXPANDED="$OUT_DIR/.src-norm.vrt"
  gdal_translate -q -ot Byte -of VRT "$INPUT" "$EXPANDED"
  SRC="$EXPANDED"
fi

# --xyz: Leaflet's tile scheme (not TMS). -w none: no HTML viewer, just tiles.
gdal2tiles.py --xyz -z "$MIN_ZOOM-$MAX_ZOOM" -w none "$SRC" "$OUT_DIR"
[ -n "$EXPANDED" ] && rm -f "$EXPANDED"

echo "Done. Copy flightdeck_pi/web/static/charts/$CHART_ID/ onto the Pi."
