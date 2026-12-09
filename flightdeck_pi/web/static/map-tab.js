/*
 * map-tab.js — the offline moving-map ("Map" tab) for the UI mock
 * ================================================================
 * A self-contained Memory-Map-style navigation view. It owns its OWN Leaflet
 * map (#navmap), separate from the small status map on the Status tab, and is
 * fed live telemetry by app.js:
 *
 *     MapTab.init()                  // build the map + wire the controls once
 *     MapTab.onTelemetry(status)     // called every tick with the GNSS status
 *     MapTab.onShow()                // called when the tab becomes visible
 *
 * This module handles the LIVE bits — ownship, vector trend, the flown track
 * (+ export), north/track-up orientation, the instruments HUD, and zoom. The
 * managed LAYERS (charts, GPX, waypoints) live in layers.js and are wired to
 * this same map via Layers.init().
 *
 * Nothing here knows the data is fake — the real app feeds the SAME status
 * shape from the WebSocket.
 */

const MapTab = (() => {
  const METRES_PER_NM = 1852;
  const FEET_PER_METRE = 3.28084;
  // Bound the in-memory track so a long flight can't grow it without limit.
  const TRACK_MAX_POINTS = 5000;
  const TRACK_MIN_STEP_M = 8; // only record a point once we've moved this far

  // Ownship symbols — each drawn in a 24×24 box pointing UP (north) so the
  // glyph rotation in applyOwnshipRotation aims it along the course.
  const SYMBOLS = {
    arrow:
      '<path d="M12 2 L20 21 L12 16 L4 21 Z" fill="currentColor" stroke="#fff" ' +
      'stroke-width="1.2" stroke-linejoin="round"/>',
    triangle:
      '<path d="M12 3 L21 21 L3 21 Z" fill="currentColor" stroke="#fff" ' +
      'stroke-width="1.2" stroke-linejoin="round"/>',
    plane:
      '<path d="M12 2 c.7 0 1 .9 1 2 v5 l8 5 v2 l-8 -2.5 v4 l2 2 v1.5 l-3 -1 -3 1 ' +
      'v-1.5 l2 -2 v-4 l-8 2.5 v-2 l8 -5 v-5 c0 -1.1 .3 -2 1 -2 z" ' +
      'fill="currentColor" stroke="#fff" stroke-width="0.7" stroke-linejoin="round"/>',
    circle:
      '<line x1="12" y1="9" x2="12" y2="1.5" stroke="currentColor" stroke-width="2.5"/>' +
      '<circle cx="12" cy="13" r="5" fill="currentColor" stroke="#fff" stroke-width="1.2"/>',
  };

  const state = {
    map: null,
    own: {
      marker: null,
      onMap: false,
      color: "#ff5a1f",
      symbol: "arrow",
      size: 34,
      lat: null,
      lon: null,
      course: 0,
    },
    trendLine: null,
    trendMin: 1,
    trendWeight: 3,
    track: { line: null, points: [], visible: true, recording: true },
    orientation: "north", // "north" | "track"
    follow: true, // keep ownship centred (vs. a stationary map the icon moves across)
    firstFixDone: false,
  };

  /* ============================================================= */
  /* Setup                                                         */
  /* ============================================================= */

  // The last fix is remembered in the browser so the map opens where you were;
  // with none yet it opens on a world view. (No home location in the code.)
  const LAST_POS_KEY = "map.lastPos";

  function startView() {
    try {
      const pos = JSON.parse(localStorage.getItem(LAST_POS_KEY) || "null");
      if (pos && Number.isFinite(pos.lat) && Number.isFinite(pos.lon))
        return { center: [pos.lat, pos.lon], zoom: 11 };
    } catch {
      /* unreadable storage: fall through to the world view */
    }
    return { center: [20, 0], zoom: 2 };
  }

  function init() {
    const start = startView();
    state.map = L.map("navmap", {
      center: start.center,
      zoom: start.zoom,
      zoomControl: false, // re-added bottom-right below, clear of the toolbar/HUD
      scrollWheelZoom: true, // wheel zoom
      touchZoom: true, // pinch zoom on touch screens
      attributionControl: true, // required attribution for the bundled data
    });
    L.control.zoom({ position: "bottomright" }).addTo(state.map);
    // Track-up: the in-house CSS rotation (map-rotate.js, ADR-0037).
    state.rotator = MapRotate.attach(state.map);

    // In track-up the whole map container turns (map-rotate.js), so every pane
    // rotates together; labels are turned back upright by CSS. The Basemaps
    // manager keeps the active base below the track/trend via bringToBack().

    // The vector trend shares the ownship colour (kept in sync on change).
    state.trendLine = L.polyline([], {
      color: state.own.color,
      weight: state.trendWeight,
      dashArray: "6 6",
      opacity: 0.95,
    }).addTo(state.map);

    // The flown track also shares the ownship colour (kept in sync on change).
    state.track.line = L.polyline([], {
      color: state.own.color,
      weight: 3,
      opacity: 0.85,
    }).addTo(state.map);

    // Active flight-plan route (drawn from t.nav, the backend source of truth).
    state.routeLayer = L.layerGroup().addTo(state.map);

    state.own.marker = createOwnship();

    wireControls();
    wireFamilies();

    // The managed layers (basemaps / GPX / waypoints) share this map.
    Layers.init(state.map, { getOwnshipLatLng });
    if (window.Overlays) Overlays.init(state.map); // client-side GeoTIFF overlays
    if (window.Traffic) Traffic.init(state.map); // TCAS-style ADS-B traffic (app.js feeds it)
    if (window.Terrain) Terrain.init(state.map); // TAWS-style terrain layer (app.js feeds it)
  }

  /** The ownship marker built from the selected symbol + size, rotated by us. */
  function createOwnship() {
    const size = state.own.size;
    const inner = SYMBOLS[state.own.symbol] || SYMBOLS.arrow;
    const icon = L.divIcon({
      className: "ownship",
      html:
        '<div class="ownship-glyph">' +
        `<svg viewBox="0 0 24 24" width="${size}" height="${size}" aria-hidden="true">` +
        inner +
        "</svg></div>",
      iconSize: [size, size],
      iconAnchor: [size / 2, size / 2],
    });
    // The glyph is rotated by applyOwnshipRotation.
    return L.marker([0, 0], { icon });
  }

  /** Rebuild the ownship marker after a symbol/size change, keeping its place. */
  function rebuildOwnship() {
    const wasOnMap = state.own.onMap;
    const latlng = state.own.marker ? state.own.marker.getLatLng() : null;
    if (state.own.marker && wasOnMap) state.map.removeLayer(state.own.marker);
    state.own.marker = createOwnship();
    if (wasOnMap) {
      if (latlng) state.own.marker.setLatLng(latlng);
      state.own.marker.addTo(state.map);
      applyOwnshipRotation();
    }
  }

  /** Current ownship position (or null) — used by the waypoint manager. */
  function getOwnshipLatLng() {
    return state.own.onMap ? state.own.marker.getLatLng() : null;
  }

  /* ============================================================= */
  /* Telemetry → map                                               */
  /* ============================================================= */

  function onTelemetry(status) {
    if (!status) return;
    updateHud(status);

    if (!status.hasFix || status.latitude == null || status.longitude == null) return;

    const here = [status.latitude, status.longitude];
    state.own.lat = status.latitude;
    state.own.lon = status.longitude;
    if (status.courseDeg != null) state.own.course = status.courseDeg;

    state.own.marker.setLatLng(here);
    if (!state.own.onMap) {
      state.own.marker.addTo(state.map);
      state.own.onMap = true;
    }
    if (!state.firstFixDone) {
      state.map.setView(here, 11); // first fix: jump in near the bundled native zoom (8)
      state.firstFixDone = true;
    } else if (state.follow) {
      state.map.panTo(here, { animate: true, duration: 0.5 });
    }

    rememberPosition(status.latitude, status.longitude);
    applyOwnshipRotation();
    updateOrientation();
    updateTrend(status);
    recordTrack(status.latitude, status.longitude);
  }

  /** Save the position for the next page load (at most once a minute). */
  let lastSaved = 0;
  function rememberPosition(lat, lon) {
    const now = Date.now();
    if (now - lastSaved < 60000) return;
    lastSaved = now;
    try {
      localStorage.setItem(LAST_POS_KEY, JSON.stringify({ lat, lon }));
    } catch {
      /* storage full or disabled: not worth surfacing */
    }
  }

  /** Instruments: altitude in feet, ground speed in knots, course in degrees. */
  function updateHud(status) {
    const alt = status.elevationM == null ? null : Math.round(status.elevationM * FEET_PER_METRE);
    setText("hud-alt", alt == null ? "—" : alt.toLocaleString());
    setText("hud-gs", status.groundSpeedKn == null ? "—" : Math.round(status.groundSpeedKn));
    setText("hud-trk", status.courseDeg == null ? "—" : pad3(Math.round(status.courseDeg) % 360));
  }

  /**
   * Rotate the ownship glyph to the course, in map (north-up) terms. In
   * track-up the whole map turns by -course, so the glyph ends up pointing
   * straight up on screen without any special case here.
   */
  function applyOwnshipRotation() {
    const el = state.own.marker.getElement();
    if (!el) return;
    const glyph = el.querySelector(".ownship-glyph");
    if (!glyph) return;
    glyph.style.transform = `rotate(${state.own.course}deg)`;
    glyph.style.color = state.own.color;
  }

  /** North-up = no rotation; track-up rotates the map so the course is up. */
  function updateOrientation() {
    // Turning the map by -course brings the current course to the top of the screen.
    state.rotator.setBearing(state.orientation === "track" ? -state.own.course : 0);
  }

  /** Project a dashed line ahead: where we'd be in N minutes at this GS. */
  function updateTrend(status) {
    if (!state.trendMin || status.groundSpeedKn == null || state.own.lat == null) {
      state.trendLine.setLatLngs([]);
      return;
    }
    const distM = status.groundSpeedKn * (state.trendMin / 60) * METRES_PER_NM;
    const end = destinationPoint(state.own.lat, state.own.lon, state.own.course, distM);
    state.trendLine.setLatLngs([[state.own.lat, state.own.lon], end]);
  }

  /** Append to the track, decimated by distance, capped in length. */
  function recordTrack(lat, lon) {
    if (!state.track.recording) return;
    const pts = state.track.points;
    const last = pts[pts.length - 1];
    if (last && haversineM(last[0], last[1], lat, lon) < TRACK_MIN_STEP_M) return;
    pts.push([lat, lon]);
    if (pts.length > TRACK_MAX_POINTS) pts.shift();
    if (state.track.visible) state.track.line.setLatLngs(pts);
  }

  /* ============================================================= */
  /* Controls                                                      */
  /* ============================================================= */

  function wireControls() {
    on("own-color", "input", (e) => {
      state.own.color = e.target.value;
      applyOwnshipRotation();
      // Trend + track share the ownship colour.
      state.trendLine.setStyle({ color: state.own.color });
      state.track.line.setStyle({ color: state.own.color });
    });
    on("own-symbol", "change", (e) => {
      state.own.symbol = e.target.value;
      rebuildOwnship();
    });
    on("own-size", "change", (e) => {
      state.own.size = Number(e.target.value);
      rebuildOwnship();
    });

    on("trend-min", "change", (e) => {
      state.trendMin = Number(e.target.value);
    });
    on("trend-weight", "change", (e) => {
      state.trendWeight = Number(e.target.value);
      state.trendLine.setStyle({ weight: state.trendWeight });
    });

    on("orient-btn", "click", () => {
      state.orientation = state.orientation === "north" ? "track" : "north";
      byId("orient-btn").textContent = state.orientation === "track" ? "Track-up" : "North-up";
      updateOrientation();
      applyOwnshipRotation();
    });

    on("follow-btn", "click", () => {
      state.follow = !state.follow;
      byId("follow-btn").textContent = state.follow ? "Follow" : "Fixed";
      byId("follow-btn").classList.toggle("is-active", state.follow);
      if (state.follow && state.own.onMap) {
        state.map.panTo(state.own.marker.getLatLng(), { animate: true });
      }
    });

    // Track On/Off — record + show, or stop + hide. Reset clears the points.
    on("track-toggle", "click", () => {
      const on = !(state.track.recording && state.track.visible);
      state.track.recording = on;
      state.track.visible = on;
      state.track.line.setLatLngs(on ? state.track.points : []);
      const btn = byId("track-toggle");
      btn.textContent = on ? "On" : "Off";
      btn.classList.toggle("is-active", on);
    });
    on("track-reset", "click", () => {
      state.track.points = [];
      state.track.line.setLatLngs([]);
    });
    on("track-export-open", "click", () => {
      if (window.openExportMenu) window.openExportMenu("Export track", (fmt) => exportTrack(fmt));
    });
  }

  /**
   * Control families: each toolbar icon expands exactly one flyout (Ownship,
   * View, Track, Basemap, Layers). One open at a time; tapping the map or
   * outside closes it.
   */
  function wireFamilies() {
    document.querySelectorAll(".tool[data-fam]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const flyout = byId("fam-" + btn.dataset.fam);
        const willOpen = flyout && !flyout.classList.contains("is-open");
        closeFamilies();
        if (willOpen) {
          flyout.classList.add("is-open");
          btn.classList.add("is-active");
        }
      });
    });
    // Clicks INSIDE the toolbar/flyouts must not reach the document closer: a
    // button that re-renders the list detaches itself, after which a .closest()
    // check would wrongly read as an "outside" click and collapse the flyout.
    document.querySelectorAll(".map-toolbar, .flyout").forEach((elm) => {
      elm.addEventListener("click", (e) => e.stopPropagation());
    });
    state.map.on("click", closeFamilies);
    document.addEventListener("click", closeFamilies);
  }

  function closeFamilies() {
    document
      .querySelectorAll(".flyout.is-open")
      .forEach((flyout) => flyout.classList.remove("is-open"));
    document.querySelectorAll(".tool.is-active").forEach((t) => t.classList.remove("is-active"));
  }

  /** Resize/recenter when the tab becomes visible (Leaflet mis-sizes if hidden). */
  function onShow() {
    if (!state.map) return;
    state.map.invalidateSize();
    state.rotator.relayout();
    if (state.follow && state.own.onMap) state.map.panTo(state.own.marker.getLatLng());
  }

  /* ============================================================= */
  /* Active flight-plan route (from t.nav)                         */
  /* ============================================================= */

  const ROUTE_MAGENTA = "#e85cff";
  const OBS_GREEN = "#2fd07a";
  const APPR_CYAN = "#27d3ff";

  // Redraw the active route from the nav telemetry. The whole layer is rebuilt
  // each push (a handful of legs — cheap) so it always matches the backend, and
  // cleared whenever no plan is active (nav === null).
  function onNav(nav) {
    if (!state.routeLayer) return;
    state.routeLayer.clearLayers();
    // OBS: a single station + a dialed radial — draw the green course line through
    // the station (extended ~100 nm each way) plus the station marker.
    if (nav && nav.mode === "obs" && nav.route && nav.route.length >= 1) {
      const st = nav.route[0];
      const crs = nav.obsCourseDeg != null ? nav.obsCourseDeg : nav.desiredTrackDeg || 0;
      const reach = 185200; // ~100 nm each side, metres
      const ahead = destinationPoint(st.lat, st.lon, crs, reach);
      const behind = destinationPoint(st.lat, st.lon, (crs + 180) % 360, reach);
      L.polyline([behind, [st.lat, st.lon], ahead], {
        color: OBS_GREEN,
        weight: 3,
        opacity: 0.9,
      }).addTo(state.routeLayer);
      const icon = L.divIcon({
        className: "route-node is-to",
        html: `<div class="mk-upright"><span class="rt-dot"></span><span class="rt-id">${esc(st.ident)}</span></div>`,
        iconSize: [10, 10],
        iconAnchor: [5, 5],
      });
      L.marker([st.lat, st.lon], { icon, interactive: false, keyboard: false }).addTo(
        state.routeLayer,
      );
      return;
    }
    if (!nav || !nav.route || nav.route.length < 2) return;
    const pts = nav.route.map((point) => [point.lat, point.lon]);

    // Approach procedures draw cyan to distinguish them from a normal magenta route.
    const color = nav.mode === "approach" ? APPR_CYAN : ROUTE_MAGENTA;
    // Full route: thin dashed under a thicker solid active-leg highlight.
    L.polyline(pts, { color, weight: 2.5, opacity: 0.85, dashArray: "4 5" }).addTo(
      state.routeLayer,
    );
    const leg = nav.activeLeg;
    if (leg != null && leg >= 1 && leg < pts.length) {
      L.polyline([pts[leg - 1], pts[leg]], { color, weight: 5, opacity: 0.95 }).addTo(
        state.routeLayer,
      );
    }

    // Node markers + idents; the active "TO" waypoint is filled, others hollow.
    nav.route.forEach((point, i) => {
      const isTo = i === leg;
      const alt =
        point.altFt != null ? `<span class="rt-alt">${Math.round(point.altFt)}</span>` : "";
      const icon = L.divIcon({
        className: "route-node" + (isTo ? " is-to" : ""),
        html: `<div class="mk-upright"><span class="rt-dot"></span><span class="rt-id">${esc(point.ident)}</span>${alt}</div>`,
        iconSize: [10, 10],
        iconAnchor: [5, 5],
      });
      L.marker([point.lat, point.lon], { icon, interactive: false, keyboard: false }).addTo(
        state.routeLayer,
      );
    });
  }

  /* ============================================================= */
  /* Track export — GPX / KML / CSV                                */
  /* ============================================================= */

  function exportTrack(fmt) {
    const pts = state.track.points;
    if (!pts.length) {
      window.alert("Track is empty.");
      return;
    }
    const stamp = new Date()
      .toISOString()
      .replace(/[:.]/g, "-")
      .replace(/-\d{3}Z$/, "Z");
    const { track, MIME } = window.ExportFormats;
    download(`track-${stamp}.${fmt}`, track[fmt](pts), MIME[fmt]);
  }

  /* ============================================================= */
  /* Geo + DOM helpers                                             */
  /* ============================================================= */

  function pad3(value) {
    return String(value).padStart(3, "0");
  }

  function byId(id) {
    return document.getElementById(id);
  }
  function setText(id, text) {
    const el = byId(id);
    if (el) el.textContent = text;
  }
  function on(id, event, handler) {
    const el = byId(id);
    if (el) el.addEventListener(event, handler);
  }

  return { init, onTelemetry, onShow, onNav };
})();
