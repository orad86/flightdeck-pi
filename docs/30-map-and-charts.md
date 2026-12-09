# The Map tab, charts, and layers

The web UI has two tabs. **Status** shows one instrument box per connected
sensor — **GPS** (ALT/GS/TRK + GNSS detail), optional **IMU** (artificial
horizon), and optional **ADS-B** (traffic table) — plus the **Start/Stop**
recording control. **Map** is a Memory-Map-style moving map. Everything is
served **offline** from the Pi (vendored Leaflet, georaster, fonts, and the
basemap tiles you fetch at setup). See
[`DATA-SOURCES.md`](../DATA-SOURCES.md) for where each bundled file comes from.

## Map tab controls

Controls are grouped into icon "families" on a left-edge toolbar; each opens one
flyout:

- **Ownship & trend** — ownship symbol (arrow / triangle / plane / circle),
  colour, and size; vector trend window (off / 1 / 3 / 5 min) and width. The
  ownship colour drives the trend and track colour.
- **View** — orientation North-up / Track-up and camera Follow / Fixed.
  Track-up turns the whole map with CSS (`map-rotate.js`, ADR-0037); labels
  stay upright, and panning by drag is off while the map is turned (zoom and
  clicks still work).
- **Track** — the flown path: On/Off, Reset, and export to GPX / KML / CSV.
- **Basemap** — the single active base layer (see below) + overlay charts.
- **Layers** — map objects: user waypoints and GPX imports (see below).

The instruments **HUD** (ALT/GS/TRK) sits at the bottom so it never covers the
track; a green/red **frame** around the map shows whether recording is on. Zoom
is the +/− control, scroll-wheel, and touch pinch.

These are GNSS-derived values: GS is speed-over-ground, TRK is course-over-ground
(from RMC/VTG) — not pitot airspeed or magnetic heading.

## ADS-B traffic (TCAS-style)

When ADS-B is enabled (see [`docs/20-deployment.md` §6](20-deployment.md) and the
`adsb` config), the Map tab overlays surrounding aircraft, rendered by
[`web/static/traffic.js`](../flightdeck_pi/web/static/traffic.js):

- One **chevron per target**, rotated to its ground track, with a data block:
  the callsign (or ICAO hex), **relative altitude** in hundreds of feet vs the
  ownship GPS altitude (e.g. `+45` = 4,500 ft above; `FLxxx` when there is no
  ownship fix), and a **climb/descend arrow** from the vertical rate.
- **Colour:** amber when **co-altitude** (within ±1,000 ft of ownship — a
  potential conflict), cyan otherwise.
- Markers update each poll and are **pruned** when a target leaves the dump1090
  snapshot (or has not been heard from for ~60 s). The whole layer clears when
  ADS-B goes disconnected. Markers are non-interactive (display-only).

The same data drives the Status tab's **ADS-B** box (a sortable traffic table
with range/bearing to each target). ADS-B is display-only and never logged
(ADR-0007).

## Basemap

The Basemap manager (single active layer) lists:

- **Local map** — the offline basemap (© OpenStreetMap · © CARTO) from
  `web/static/tiles/`. The repo ships no tiles (ADR-0037): fetch them for your
  area with `TILE_CONTACT=you@example.org scripts/fetch-tiles.sh …` (see
  [`docs/20-deployment.md` §5](20-deployment.md) and the script header; follow
  the provider's terms).
- **Charts** — pre-tiled georeferenced GeoTIFFs (ADR-0006), one entry each, with
  a remove control.

### Provisioning a chart (pre-tiling)

Real aeronautical/marine charts are large (100s of MB) — too big to decode in a
browser — so each is **pre-tiled once on a workstation** and the resulting tiles
are copied onto the Pi. No GDAL runs on the Pi.

On a machine with **GDAL ≥ 3.1**:

```sh
scripts/build-chart-tiles.sh CHART.tif <chart-id> <minZoom> <maxZoom> "Display name"
# e.g.
scripts/build-chart-tiles.sh CVFR-North.tif cvfr-north 6 12 "CVFR North"
```

This writes `flightdeck_pi/web/static/charts/<chart-id>/{z}/{x}/{y}.png` plus a
`chart.json` (name, WGS84 bounds, zoom range). It handles paletted charts
(expanded to RGBA), non-8-bit rasters (converted to Byte), and any CRS (corners
reprojected to WGS84). The chart **must be georeferenced** — a plain or
engineering-CRS TIFF has no real-world coordinates and can't be placed. If yours
isn't, assign control points first, e.g.:

```sh
gdal_translate -a_srs EPSG:4326 \
  -gcp 0 0    <lon_TL> <lat_TL>  -gcp <W> 0   <lon_TR> <lat_TR> \
  -gcp <W> <H> <lon_BR> <lat_BR> -gcp 0 <H>   <lon_BL> <lat_BL> \
  chart.tif chart_gcps.tif
gdalwarp -t_srs EPSG:4326 chart_gcps.tif chart_geo.tif   # then build-chart-tiles.sh chart_geo.tif …
```

**Getting tiles onto the Pi.** Copy the `charts/<chart-id>/` directories into
`/opt/flightdeck-pi/flightdeck_pi/web/static/charts/` (e.g. from a USB
drive) and `chown -R flightdeck:flightdeck` them. Tiling into the clone
**before** running `scripts/install.sh` is simplest: the install copies them
along and sets the owner (`docs/20-deployment.md` §5). `web/static/charts/` is gitignored (the
tiles are large and provisioned per deployment); the app lists whatever is
present via `GET /api/charts`.

## Overlay charts (client-side)

For moderate charts you can add a GeoTIFF straight from the UI: **Basemap ▸
Overlay charts ▸ Add TIFF**. The browser decodes it with `georaster` and draws
it **on top** of the basemap, with an opacity slider, zoom-to, and remove. The
raw `.tif` is stored on the device (`/api/overlays`) so the overlay survives a
restart.

Because decoding happens in the browser, **very large charts (100s of MB) are
slow or may crash on a tablet** — pre-tile those as basemaps instead.

## Layers (objects)

The Layers manager holds **map objects**, all individually editable and
persisted server-side (`GET/PUT /api/objects`), so they survive a restart:

- **Waypoints** — add on the map; edit name, symbol, colour, and coordinates;
  remove.
- **GPX import** — a loaded `.gpx` is **exploded into individual objects**
  (waypoints, routes, tracks) that behave exactly like user-created ones.
- **Clear** removes all objects; **Export** writes the waypoints to GPX/KML/CSV.

## Runtime data

The web layer reads/writes these under the runtime data dir
(`<state_file dir>`, e.g. `/var/lib/flightdeck-pi/`):

| Path | Holds |
| --- | --- |
| `objects.json` | map objects (waypoints + GPX routes/tracks) |
| `overlays/` | uploaded overlay GeoTIFFs (rendered client-side) |
| `state.json` | persisted logging device selection |

Recording integrity is unaffected: the web layer only ever reads `AppState` and
writes these files off the data path (ADR-0001, ADR-0004).
