/*
 * terrain.js — offline terrain-awareness (TAWS-style) layer for the Map tab
 * ==========================================================================
 * Ported from a private predecessor project (its terrain advisory / GPWS layer). Paints the
 * ground by height RELATIVE to the ownship's live GPS altitude and raises an
 * ADVISORY when terrain along the track gets close. Two hooks, wired like the
 * other map layers:
 *
 *     Terrain.init(map)              // load the DEM + attach the layer (once)
 *     Terrain.onTelemetry(status)    // called every /ws push with t.status
 *
 * The elevation model is a compact COG built off-device by scripts/build-terrain.sh
 * and decoded in the browser with the vendored georaster (same path as overlays.js
 * — no GDAL on the Pi). Colour follows the accepted TAWS terrain-awareness
 * display (TAD): terrain is shaded by its height RELATIVE to the ownship altitude
 * (red > 2000 ft above, amber near/above, green below), and Forward-Looking
 * Terrain Avoidance (FLTA) raises a caution ~60 s / warning ~30 s before a
 * predicted terrain conflict. See docs/60-terrain-and-tcas.md for the standards.
 *
 * Honesty rule (ADR-0009 spirit): everything here is ADVISORY and display-only.
 * It reads existing telemetry and NEVER touches recording or broadcast (ADR-0018,
 * ADR-0004). If the DEM is absent or the georaster libs don't load, the whole
 * module silently no-ops — the map is unaffected.
 */

const Terrain = (() => {
  const FEET_PER_METRE = 3.28084;
  const NODATA = -32768; // matches build-terrain.sh
  const SRC = "terrain/terrain.tif";
  const METRES_PER_NM = 1852;

  // Recolour only when the ownship altitude has moved this far — redrawing the
  // whole raster on every 10 Hz push would thrash the tablet.
  const REDRAW_STEP_FT = 100;

  // AGL readout bands (ft) — auxiliary radio-altitude-style readout.
  const AGL_GREEN = 1000;
  const AGL_ORANGE = 500;

  // Forward-Looking Terrain Avoidance (FLTA), per the TAWS standard: a
  // caution ~60 s before a predicted terrain conflict, a warning ~30 s before. A
  // "conflict" = terrain rising to within the Required Terrain Clearance (RTC)
  // floor of the (level-projected) flight path. Advisory only, no control
  // authority (ADR-0018).
  const FLTA_CAUTION_S = 60;
  const FLTA_WARNING_S = 30;
  const RTC_FLOOR_FT = 500; // required terrain clearance below the flight path
  const LOOKAHEAD_MIN_NM = 1.0; // scan at least this far, even when slow/stopped
  const LOOKAHEAD_STEP_S = 5; // sample the projected track every N seconds

  // Coarse in-memory grid used ONLY for point sampling (AGL + terrain-ahead).
  // The display layer renders the full COG; this is a small resampled copy so we
  // can read an elevation synchronously without a GDAL/geoblaze dependency.
  const SAMPLE_CAP = 600; // max dimension of the coarse sampling grid

  let _map = null;
  let _layer = null; // GeoRasterLayer (the coloured overlay)
  let _georaster = null;
  let _cache = null; // { vals:[row][col], w, h, x0, y0, dx, dy } in degrees
  let _enabled = false; // a usable DEM has loaded
  let _visible = false; // toggled on in the Basemap flyout
  let _opacity = 0.8; // global multiplier on the per-band alpha (slider 0.2–1.0)
  let _ownAltFt = null;
  let _lastRedrawFt = null;

  /* ============================================================= */
  /* Setup / load                                                  */
  /* ============================================================= */

  async function init(map) {
    _map = map;
    wireControls();
    restorePrefs();
    await load();
  }

  async function load() {
    if (typeof parseGeoraster === "undefined" || typeof GeoRasterLayer === "undefined") {
      return; // georaster scripts didn't load — leave terrain absent
    }
    let buffer;
    try {
      const res = await fetch(SRC);
      if (!res.ok) return; // no DEM bundled on this device — silently absent
      buffer = await res.arrayBuffer();
    } catch {
      return; // offline / missing — no-op
    }
    try {
      _georaster = await parseGeoraster(buffer);
    } catch {
      return; // not a georeferenced TIFF — no-op
    }
    _layer = new GeoRasterLayer({
      georaster: _georaster,
      opacity: 1, // per-pixel alpha carries the blend; slider scales it
      resolution: 256,
      pixelValuesToColorFn: (vals) => colorFor(vals && vals[0]),
    });
    await buildSampleCache();
    _enabled = true;
    setEnabledUI(true);
    if (_visible) show();
  }

  /** Resample the DEM down to a small grid we can sample synchronously. */
  async function buildSampleCache() {
    const raster = _georaster;
    if (!raster || raster.width == null || raster.height == null) return;
    const scale = Math.min(SAMPLE_CAP / raster.width, SAMPLE_CAP / raster.height, 1);
    const width = Math.max(1, Math.round(raster.width * scale));
    const height = Math.max(1, Math.round(raster.height * scale));
    let vals = null;
    try {
      if (typeof raster.getValues === "function") {
        const out = await raster.getValues({
          left: 0,
          top: 0,
          right: raster.width,
          bottom: raster.height,
          width: width,
          height: height,
          resampleMethod: "bilinear",
        });
        vals = out && out[0]; // band 0 → [row][col]
      } else if (raster.values && raster.values[0]) {
        vals = strideValues(raster.values[0], raster.width, raster.height, width, height);
      }
    } catch {
      if (raster.values && raster.values[0])
        vals = strideValues(raster.values[0], raster.width, raster.height, width, height);
    }
    if (!vals) return; // sampling unavailable → display works, alerts stay off
    _cache = {
      vals,
      w: width,
      h: height,
      x0: raster.xmin,
      y0: raster.ymax,
      dx: (raster.xmax - raster.xmin) / width,
      dy: (raster.ymax - raster.ymin) / height,
    };
  }

  /** Nearest-neighbour downsample of an eager [row][col] grid (fallback path). */
  function strideValues(src, sw, sh, width, height) {
    const out = [];
    for (let rowIdx = 0; rowIdx < height; rowIdx++) {
      const sr = Math.min(sh - 1, Math.floor((rowIdx * sh) / height));
      const row = new Array(width);
      for (let colIdx = 0; colIdx < width; colIdx++) {
        const sc = Math.min(sw - 1, Math.floor((colIdx * sw) / width));
        row[colIdx] = src[sr] ? src[sr][sc] : null;
      }
      out.push(row);
    }
    return out;
  }

  /* ============================================================= */
  /* Telemetry → colour + AGL + terrain-ahead advisory             */
  /* ============================================================= */

  function onTelemetry(status) {
    if (!_enabled || !_visible) {
      setAgl(null);
      clearAlert();
      return;
    }
    if (!status || !status.hasFix || status.latitude == null || status.longitude == null) {
      setAgl(null);
      return;
    }
    _ownAltFt = status.elevationM != null ? status.elevationM * FEET_PER_METRE : null;
    maybeRedraw();
    if (_ownAltFt == null) {
      setAgl(null);
      clearAlert();
      return;
    }
    const elevM = sampleElevM(status.latitude, status.longitude);
    setAgl(elevM == null ? null : Math.round(_ownAltFt - elevM * FEET_PER_METRE));
    applyTerrainAlert(scanAhead(status));
  }

  /** Redraw (recolour) the raster only when altitude has moved a band's worth. */
  function maybeRedraw() {
    if (!_layer || _ownAltFt == null) return;
    if (_lastRedrawFt != null && Math.abs(_ownAltFt - _lastRedrawFt) < REDRAW_STEP_FT) return;
    _lastRedrawFt = _ownAltFt;
    if (_visible && _layer.redraw) _layer.redraw();
  }

  /**
   * FLTA: walk the projected ground track and find the EARLIEST time the terrain
   * penetrates the RTC floor below the (level-projected) flight path. Conflict
   * within FLTA_WARNING_S → warning; within FLTA_CAUTION_S → caution.
   */
  function scanAhead(status) {
    if (status.courseDeg == null || status.groundSpeedKn == null) return "none";
    // Keep a useful look-ahead even when slow/stopped: at least LOOKAHEAD_MIN_NM
    // over the full caution window.
    const gsKn = Math.max(status.groundSpeedKn, (LOOKAHEAD_MIN_NM * 3600) / FLTA_CAUTION_S);
    for (let t = LOOKAHEAD_STEP_S; t <= FLTA_CAUTION_S; t += LOOKAHEAD_STEP_S) {
      const nm = gsKn * (t / 3600);
      const [lat, lon] = destinationPoint(
        status.latitude,
        status.longitude,
        status.courseDeg,
        nm * METRES_PER_NM,
      );
      const elevM = sampleElevM(lat, lon);
      if (elevM == null) continue;
      const clearance = _ownAltFt - elevM * FEET_PER_METRE; // level projection
      if (clearance < RTC_FLOOR_FT) {
        return t <= FLTA_WARNING_S ? "warning" : "caution"; // earliest breach wins
      }
    }
    return "none";
  }

  function applyTerrainAlert(level) {
    if (!window.Alerts) return;
    // Standard TAWS phraseology: "CAUTION TERRAIN" (amber) / "TERRAIN … PULL UP" (red).
    if (level === "warning") Alerts.set("terrain", "warning", "TERRAIN — PULL UP");
    else if (level === "caution") Alerts.set("terrain", "caution", "CAUTION TERRAIN");
    else Alerts.set("terrain", "none", null);
  }

  function clearAlert() {
    if (window.Alerts) Alerts.set("terrain", "none", null);
  }

  /** Sample terrain elevation (metres MSL) at a lat/lon, or null if unknown. */
  function sampleElevM(lat, lon) {
    if (!_cache) return null;
    const cache = _cache;
    const col = Math.round((lon - cache.x0) / cache.dx);
    const row = Math.round((cache.y0 - lat) / cache.dy); // rows run north→south
    if (col < 0 || row < 0 || col >= cache.w || row >= cache.h) return null;
    const elev = cache.vals[row] ? cache.vals[row][col] : null;
    if (elev == null || elev === NODATA || elev <= -1000 || Number.isNaN(elev)) return null;
    return elev;
  }

  /* ============================================================= */
  /* Colouring — FMS relative-altitude bands                       */
  /* ============================================================= */

  // Colour by terrain height RELATIVE to the ownship altitude, following the
  // accepted Honeywell EGPWS terrain-awareness display (TAD) bands
  // (rel = terrainFt − ownAltFt; + means terrain ABOVE you = hazard). Each band
  // carries its own alpha (denser = more hazardous) to echo the TAD's dot-density
  // shading. Returns a CSS colour, or undefined for transparent.
  function colorFor(elevM) {
    if (elevM == null || elevM === NODATA || elevM <= -1000 || Number.isNaN(elevM)) return;
    const elevFt = elevM * FEET_PER_METRE;
    if (_ownAltFt == null) return hypsometric(elevFt); // pre-fix: muted terrain tint
    const rel = elevFt - _ownAltFt; // feet of terrain above ownship (+ = hazard)
    let band;
    if (rel > 2000)
      band = [0xdc, 0x28, 0x28, 0.8]; // red — > 2000 ft above
    else if (rel > 1000)
      band = [0xe6, 0xb0, 0x00, 0.66]; // amber — 1000–2000 above
    else if (rel > -500)
      band = [0xe6, 0xb0, 0x00, 0.42]; // amber (light) — −500..+1000
    else if (rel > -1000)
      band = [0x2f, 0xa8, 0x4a, 0.36]; // green — 500–1000 below
    else if (rel > -2000)
      band = [0x2f, 0xa8, 0x4a, 0.22]; // green (light) — 1000–2000 below
    else return; // > 2000 ft below — no significant terrain (black/transparent)
    return `rgba(${band[0]},${band[1]},${band[2]},${(band[3] * _opacity).toFixed(3)})`;
  }

  /** Subtle absolute tint shown before the first fix (no ownship altitude yet). */
  function hypsometric(elevFt) {
    const t = Math.max(0, Math.min(1, elevFt / 6000)); // 0..6000 ft → green→brown
    const red = Math.round(120 + 90 * t);
    const green = Math.round(140 - 60 * t);
    const blue = Math.round(90 - 40 * t);
    return `rgba(${red},${green},${blue},${(0.28 * _opacity).toFixed(3)})`;
  }

  /* ============================================================= */
  /* Toggle / opacity / HUD                                         */
  /* ============================================================= */

  function show() {
    if (!_layer || !_map) return;
    _layer.addTo(_map);
    _visible = true;
    _lastRedrawFt = null; // force a recolour at the current altitude
    maybeRedraw();
    persistPrefs();
    setToggleUI(true);
  }

  function hide() {
    if (_layer && _map) _map.removeLayer(_layer);
    _visible = false;
    setAgl(null);
    clearAlert();
    persistPrefs();
    setToggleUI(false);
  }

  function toggle() {
    if (!_enabled) return;
    if (_visible) hide();
    else show();
  }

  function setOpacity(pct) {
    _opacity = Math.max(0.2, Math.min(1, pct / 100));
    _lastRedrawFt = null;
    if (_visible && _layer && _layer.redraw) _layer.redraw();
    persistPrefs();
  }

  function setAgl(ft) {
    const item = byId("hud-agl-item");
    const el = byId("hud-agl");
    if (!el) return;
    if (ft == null) {
      if (item) item.hidden = true;
      return;
    }
    if (item) item.hidden = false;
    el.textContent = ft <= 0 ? "0" : ft.toLocaleString();
    el.style.color = ft > AGL_GREEN ? "#a6ff00" : ft > AGL_ORANGE ? "#ff9900" : "#ff4d4d";
  }

  /* ============================================================= */
  /* Controls / prefs / helpers                                    */
  /* ============================================================= */

  function wireControls() {
    on("terrain-toggle", "click", toggle);
    on("terrain-opacity", "input", (e) => setOpacity(Number(e.target.value)));
  }

  function setEnabledUI(ok) {
    const btn = byId("terrain-toggle");
    if (btn) btn.disabled = !ok;
    const row = byId("terrain-controls");
    if (row && !ok) row.hidden = true;
  }

  function setToggleUI(on) {
    const btn = byId("terrain-toggle");
    if (btn) {
      btn.textContent = on ? "On" : "Off";
      btn.classList.toggle("is-active", on);
    }
    const row = byId("terrain-controls");
    if (row) row.hidden = !on;
  }

  function restorePrefs() {
    try {
      const visible = localStorage.getItem("terrain.visible");
      const opacity = localStorage.getItem("terrain.opacity");
      if (opacity != null) _opacity = Math.max(0.2, Math.min(1, Number(opacity)));
      _visible = visible === "1";
      const slider = byId("terrain-opacity");
      if (slider) slider.value = String(Math.round(_opacity * 100));
    } catch {
      /* localStorage unavailable — use defaults */
    }
  }

  function persistPrefs() {
    try {
      localStorage.setItem("terrain.visible", _visible ? "1" : "0");
      localStorage.setItem("terrain.opacity", String(_opacity.toFixed(3)));
    } catch {
      /* ignore */
    }
  }

  function byId(id) {
    return document.getElementById(id);
  }
  function on(id, event, handler) {
    const el = byId(id);
    if (el) el.addEventListener(event, handler);
  }

  return { init, onTelemetry };
})();

window.Terrain = Terrain;
