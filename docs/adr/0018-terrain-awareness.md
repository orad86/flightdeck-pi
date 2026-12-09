# ADR-0018 · Terrain awareness (TAWS-style) as a client-side map layer

**Status:** Accepted (data source amended by ADR-0037) · **Date:** 2026-07-01
**Builds on:** ADR-0003 (offline Leaflet tiles), ADR-0004 (web off the data path),
ADR-0006 (GeoTIFF pre-processing off-device), ADR-0007 (display-only sensors).

## Context

The original FMS (a private predecessor project, 2021) had a terrain-awareness/GPWS layer
(`terrain_advisory`) that shaded the moving map by terrain height relative to the
aircraft and called out close terrain. We want the same on the datalogger's web
map — as a **toggleable layer** with **advisory alerting** and **voice callouts**.

Constraints that shaped the decision:

1. **Recording integrity is paramount (ADR-0001).** Terrain awareness is
   situational only; it must not add anything to the data path or risk the
   logger/broadcaster.
2. **Offline appliance (ADR-0003).** All elevation data must be bundled — no
   network at the field site.
3. **Lean runtime deps (ADR-0006).** No GDAL/numpy/rasterio on the Pi; heavy
   raster work is author-time only (as with the chart tiles).
4. **Honesty rule (ADR-0009).** No synthetic authority. This is *advisory*, not a
   certified TAWS.
5. **Follow accepted aviation standards** for the display colours, the alert
   logic, and the aural phraseology — not ad-hoc thresholds.

Two design questions: where does the elevation data live and get decoded, and
where does the alert logic run?

## Decision

**Ship terrain awareness entirely in the web UI's static layer, decoding a
bundled SRTM DEM in the browser and consuming existing telemetry — the Python
data path is untouched.**

- **Data.** `scripts/build-terrain.sh` (GDAL, author-time) merges the SRTM
  1-arc-second tiles for the charted region, **downsamples to ~3 arc-sec** and
  writes a compact **Cloud-Optimized GeoTIFF** (`web/static/terrain/terrain.tif`,
  ~11 MB). The browser decodes it with the already-vendored **georaster** (same
  path as `overlays.js`) — no GDAL on the device.
- **Display colours follow the Honeywell EGPWS terrain-awareness display (TAD).**
  `terrain.js` colours each pixel by terrain height **relative to the ownship GPS
  altitude** (`rel = terrainFt − ownAltFt`): **red** > 2000 ft above, **amber**
  1000–2000 ft above, **light amber** −500 to +1000 ft, **green** 500–1000 ft
  below, **light green** 1000–2000 ft below, **transparent** > 2000 ft below. It
  recolours as the aircraft climbs/descends.
- **Alerting follows Forward-Looking Terrain Avoidance (FLTA).** The track is
  projected ahead; if terrain penetrates a required-terrain-clearance floor
  within ~30 s → **warning**, within ~60 s → **caution**. Standard phraseology:
  **"CAUTION TERRAIN"** (amber) and **"TERRAIN … PULL UP"** (red). An auxiliary
  **AGL** readout is shown on the HUD.
- **Annunciation + aural are shared** (`alerts.js`): one banner (amber caution /
  red warning, the master-warning colour convention) plus offline pre-recorded
  callouts (`scripts/build-alert-audio.py` renders a clear male voice, band-limited
  like a flight-deck speaker, with the classic **"whoop-whoop"** before PULL UP).
  Web Audio is unlocked on the first user gesture; a synthesized beep is the
  fallback if a clip can't play.
- **No data-path or backend change.** It reads `status.elevationM`,
  `status.courseDeg`, `status.groundSpeedKn` from the existing `/ws` push. The
  layer toggle and opacity live in the UI (localStorage). **No new `EVT_*`
  codes and no config keys.** If the DEM or georaster is absent, the module
  silently no-ops.

## Alternatives considered

- **Server-side terrain sampling in pure Python (unit-testable).** Fits the
  `navigation.py` culture, but it would add elevation I/O to the backend and a
  second data artifact, and rendering belongs in the browser regardless. Keeping
  everything client-side gives the strongest data-path guarantee. Rejected.
- **Pre-tiled hypsometric PNG "basemap".** Cheap and light, but a static image
  can't recolour relative to live altitude — which *is* the EGPWS TAD. Kept only
  as a fallback if COG decode proves too heavy on the tablet.
- **Full-resolution 1-arc-sec DEM (~223 MB).** Too large to bundle and too heavy
  to decode in a browser. Downsampled to ~3 arc-sec (~11 MB) — ample for
  awareness; the chart basemap carries fine detail.

## Consequences

- One ~11 MB bundled asset; **no new runtime dependency**. A terrain/georaster
  fault can only blank the terrain layer — recording and broadcast are untouched.
- **Advisory-grade only** (not a certified TAWS): position/altitude come from a
  single GPS, the DEM is downsampled, and there is no control authority. This is
  stated in the UI docs.
- Establishes the shared `alerts.js` annunciator + aural, which **ADR-0019** (TCAS
  traffic advisory, **TA-only**) reuses.
