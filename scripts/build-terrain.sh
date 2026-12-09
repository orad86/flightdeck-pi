#!/usr/bin/env bash
#
# build-terrain.sh — build the offline terrain DEM for the Map tab's Terrain layer.
#
# The Terrain layer (terrain.js, ADR-0018) colours the ground by height ABOVE the
# ownship's live GPS altitude, TAWS-style. It needs an elevation model on the
# device. The source is SRTM or its reprocessed successor NASADEM (NASA, public
# domain; ADR-0037). Raw 1-arc-second tiles are ~25 MB EACH, far too heavy to decode in a
# browser for a large region (see overlays.js). So we merge, clip and (for big
# regions) DOWNSAMPLE them ONCE, off the Pi, into a single compact Cloud-Optimized
# GeoTIFF (COG) with overviews. The browser then decodes only the overview it
# needs via the vendored georaster — no GDAL at runtime (same policy as the chart
# tiles, ADR-0003 / ADR-0006).
#
# Run this on a workstation with GDAL >= 3.1, then copy the output onto the Pi
# under flightdeck_pi/web/static/terrain/. terrain.js loads terrain/terrain.tif
# automatically (and no-ops if it is absent).
#
# Usage:
#   scripts/build-terrain.sh SRC_DIR [ARC_SECONDS] [WEST SOUTH EAST NORTH]
#
#   SRC_DIR      directory of SRTM or NASADEM 1-arc-second *.tif tiles.
#   ARC_SECONDS  target resolution; default 3 (~90 m). Use 1 for full detail
#                (bigger, heavier to decode); 3 is plenty for terrain awareness.
#   WEST..NORTH  optional clip box in degrees; default = the union of the inputs.
#
# Example:
#   scripts/build-terrain.sh ~/srtm 3 34 29 37 34          # the bundled file, ~90 m
#   scripts/build-terrain.sh ~/srtm 1 34.4 31.5 35.8 33.2  # smaller box, full res
#
# Requires: gdalbuildvrt, gdalwarp, gdal_translate, gdalinfo (all from GDAL).
set -euo pipefail

if [ "$#" -lt 1 ]; then
  grep '^#' "$0" | sed 's/^# \{0,1\}//'   # print the header as help
  exit 1
fi

SRC_DIR="$1"
ARC_SECONDS="${2:-3}"

# SRTM voids and the DEM's fill value are -32768; keep it as nodata so gaps and
# ocean voids stay transparent rather than painting as sea-level terrain.
NODATA=-32768

# Output next to the app's static dir so it is served at /terrain/terrain.tif.
STATIC_DIR="$(cd "$(dirname "$0")/.." && pwd)/flightdeck_pi/web/static"
OUT_DIR="$STATIC_DIR/terrain"
OUT="$OUT_DIR/terrain.tif"

for tool in gdalbuildvrt gdalwarp gdal_translate gdalinfo; do
  command -v "$tool" >/dev/null 2>&1 || { echo "error: '$tool' not found (install GDAL >= 3.1)" >&2; exit 2; }
done
[ -d "$SRC_DIR" ] || { echo "error: SRC_DIR '$SRC_DIR' not found" >&2; exit 2; }

# Collect the source tiles. find -iname is case-insensitive AND lists each file
# once (a *.tif/*.TIF glob would double-count on a case-insensitive filesystem),
# and this avoids bash-4-only `mapfile` so it runs on macOS's bash 3.2 too.
TILES=()
while IFS= read -r t; do TILES+=("$t"); done < <(
  find "$SRC_DIR" -maxdepth 1 -type f \( -iname '*.tif' -o -iname '*.tiff' \) | sort
)
[ "${#TILES[@]}" -gt 0 ] || { echo "error: no *.tif tiles in '$SRC_DIR'" >&2; exit 2; }

# Target ground sampling distance in degrees (SRTM is already EPSG:4326).
RES="$(awk -v a="$ARC_SECONDS" 'BEGIN{printf "%.10f", a/3600.0}')"

echo "Building terrain DEM from ${#TILES[@]} tile(s) -> $OUT (${ARC_SECONDS}\" ~ ${RES} deg)…"
mkdir -p "$OUT_DIR"

WORK="$(mktemp -d -t terrain)"
trap 'rm -rf "$WORK"' EXIT

# 1) Virtual mosaic of all source tiles (no data copied). Irregular tile sets are
#    fine — gdalbuildvrt fills the gaps with nodata.
gdalbuildvrt -q -vrtnodata "$NODATA" "$WORK/mosaic.vrt" "${TILES[@]}"

# 2) Resample to the target resolution (bilinear = smooth terrain), optionally
#    clipping to an explicit box. Bilinear is right for a continuous surface.
WARP_ARGS=(-q -r bilinear -tr "$RES" "$RES" -srcnodata "$NODATA" -dstnodata "$NODATA" -ot Int16)
if [ "$#" -ge 6 ]; then
  WARP_ARGS+=(-te "$3" "$4" "$5" "$6")   # WEST SOUTH EAST NORTH
fi
gdalwarp "${WARP_ARGS[@]}" "$WORK/mosaic.vrt" "$WORK/warped.tif"

# 3) Write a Cloud-Optimized GeoTIFF with overviews. DEFLATE+PREDICTOR=2 packs
#    integer elevation tightly; the COG driver builds overviews so the browser
#    can pull a coarse level when zoomed out.
gdal_translate -q -of COG \
  -a_nodata "$NODATA" \
  -co COMPRESS=DEFLATE -co PREDICTOR=2 -co BLOCKSIZE=256 \
  -co RESAMPLING=BILINEAR -co OVERVIEW_RESAMPLING=BILINEAR \
  "$WORK/warped.tif" "$OUT"

SIZE="$(du -h "$OUT" | cut -f1)"
BOUNDS="$(gdalinfo -json "$OUT" | python3 -c 'import json,sys;c=json.load(sys.stdin)["cornerCoordinates"];p=[c["lowerLeft"],c["upperRight"]];print(f"[{p[0][1]:.3f},{p[0][0]:.3f}]..[{p[1][1]:.3f},{p[1][0]:.3f}]")' 2>/dev/null || echo "?")"
echo "Done: $OUT ($SIZE, bounds S,W..N,E $BOUNDS)."
echo "Copy flightdeck_pi/web/static/terrain/ onto the Pi (terrain.js loads it automatically)."
