# ADR-0006 · GeoTIFF charts via server-side pre-tiling

**Status:** Accepted · **Date:** 2026-06-08
**Builds on:** ADR-0003 (offline Leaflet with local tiles).

## Context

The Map tab needs to display georeferenced raster charts (aviation sectionals,
marine charts). Real charts are large — **~200 MB GeoTIFFs**. The client is an
iOS browser on the Pi's offline access point, and the Pi must stay lean (no
heavy runtime dependencies; ADR keeps runtime deps to pyserial/PyYAML/FastAPI/
uvicorn).

Two ways to render a GeoTIFF chart:

1. **Client-side decode** (e.g. `georaster` / `geotiff.js` in the browser).
2. **Server-side pre-tiling** into `{z}/{x}/{y}.png` tiles, served statically.

## Decision

**Pre-tile each chart once, as an authoring step, and serve it as static tiles.**

- `scripts/build-chart-tiles.sh` wraps `gdal2tiles.py --xyz` to convert a
  georeferenced `.tif` into `web/static/charts/<id>/{z}/{x}/{y}.png`, plus a
  `chart.json` (display name, WGS84 bounds, zoom range).
- The build runs **off the Pi** on a workstation with GDAL; the output directory
  is copied onto the Pi. **GDAL is never a runtime dependency** — the Pi only
  serves static PNGs, exactly as it already serves the bundled basemap (ADR-0003).
- `GET /api/charts` scans `static/charts/*/chart.json` and lists the charts; the
  Map tab's Basemap manager adds each as a selectable Leaflet tile layer (with
  its bounds + zoom range) and fits to it on select.

## Alternatives considered

- **Client-side decode (georaster).** True "open a .tif" UX with no server step,
  and great for the mock. But a 200 MB GeoTIFF cannot be decoded in an iOS Safari
  tab — it exhausts memory and crashes. Even Cloud-Optimized GeoTIFF range-reads
  are fragile for full-screen charts on a tablet. Rejected for the appliance;
  kept only in the UI mock for moderate test files.
- **GDAL on the Pi at runtime.** Would allow uploading a TIFF and tiling
  on-device, but adds a heavy ARM toolchain and CPU/RAM pressure to a unit whose
  top priority is uninterrupted recording. Rejected (needs an ADR to add).

## Consequences

- The browser only ever fetches the small PNG tiles in view — smooth at any
  chart size, fully offline.
- Producing a chart is a one-time prep step (documented in the script header);
  charts are dropped into `static/charts/` and appear automatically.
- Bundled chart tile directories can be large; `.gitignore` excludes
  `web/static/charts/` so big binaries don't land in the repo (charts are
  provisioned per deployment).
