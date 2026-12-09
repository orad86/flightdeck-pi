/*
 * traffic.js — TCAS-style ADS-B traffic layer for the Map tab
 * ===========================================================
 * Exposes window.Traffic with two hooks, wired from map-tab.js + app.js:
 *
 *   Traffic.init(map)              // attach a layer group to the nav map (once)
 *   Traffic.update(adsb, status)   // called on every /ws push with t.adsb + t.status
 *
 * Each aircraft is drawn with standard TCAS symbology (ADR-0019): a hollow cyan
 * diamond for other traffic, a filled cyan diamond for proximate traffic, and a
 * filled amber circle for a Traffic Advisory (TA). A short vector shows the ADS-B
 * ground track, and a TCAS data block gives relative altitude (hundreds of feet
 * vs the ownship GPS altitude) with a climb/descend arrow.
 *
 * TA classification follows the FAA "Introduction to TCAS II v7.1" sensitivity
 * levels — a tau (time-to-CPA) test with a DMOD range floor and a ZTHR altitude
 * threshold, scaled by own altitude. This app is deliberately **TA-ONLY**: it has
 * no transponder coordination and no control authority, so it never issues a
 * Resolution Advisory (no red RA square, no climb/descend guidance). A TA drives
 * the shared annunciator + "TRAFFIC, TRAFFIC" aural (alerts.js).
 *
 * Nothing here is on the recording path — ADS-B is display-only (ADR-0007).
 */

const Traffic = (() => {
  const FEET_PER_METRE = 3.28084;
  const STALE_HIDE_S = 60; // drop a target we haven't heard from this long
  const COLOR_OTHER = "#0f8ea8"; // cyan — other & proximate traffic
  const COLOR_TA = "#d99400"; // amber — traffic advisory
  const VS_ARROW_FPM = 500; // show a climb/descend arrow above this rate (TCAS standard)

  // Proximate traffic (filled diamond): close in range AND altitude, but not a TA.
  const PROX_RANGE_NM = 6;
  const PROX_ALT_FT = 1200;

  // TCAS II TA thresholds by own altitude, per the FAA "Introduction to TCAS II
  // v7.1" sensitivity-level table. Row = [ownAltCeilingFt, tauS, dmodNm, zthrFt].
  // The lowest bands are AGL in a real TCAS; we only have MSL, so own MSL selects
  // the band (a documented approximation — fine for an advisory). RA rows are
  // intentionally omitted: this app is TA-ONLY.
  const TA_SL = [
    [1000, 20, 0.3, 850],
    [2350, 25, 0.33, 850],
    [5000, 30, 0.48, 850],
    [10000, 40, 0.75, 850],
    [20000, 45, 1.0, 850],
    [42000, 48, 1.3, 850],
    [Infinity, 48, 1.3, 1200],
  ];

  let _map = null;
  let _layer = null;
  const _markers = new Map(); // hex -> L.marker

  function init(map) {
    _map = map;
    _layer = L.layerGroup().addTo(map);
  }

  /** Reconcile the marker set with the latest aircraft snapshot. */
  function update(adsb, status) {
    if (!_map || !_layer) return;
    const list = (adsb && adsb.aircraft) || [];
    const own = ownship(status);

    const seen = new Set();
    let anyTA = false;
    for (const aircraft of list) {
      if (aircraft.lat == null || aircraft.lon == null) continue;
      if (aircraft.seenS != null && aircraft.seenS > STALE_HIDE_S) continue;
      seen.add(aircraft.hex);
      const { cls, relFt } = classify(aircraft, own);
      if (cls === "ta") anyTA = true;
      const icon = buildIcon(aircraft, cls, relFt);
      let marker = _markers.get(aircraft.hex);
      if (!marker) {
        marker = L.marker([aircraft.lat, aircraft.lon], {
          icon,
          interactive: false,
          keyboard: false,
        }).addTo(_layer);
        _markers.set(aircraft.hex, marker);
      } else {
        marker.setLatLng([aircraft.lat, aircraft.lon]);
        marker.setIcon(icon);
      }
    }

    // Prune targets no longer present in the snapshot.
    for (const [hex, marker] of _markers) {
      if (!seen.has(hex)) {
        _layer.removeLayer(marker);
        _markers.delete(hex);
      }
    }

    // A TA drives the shared annunciator + "TRAFFIC, TRAFFIC" aural. TA-only:
    // traffic never rises to a "warning"/RA level (alerts.js has no traffic RA).
    if (window.Alerts) Alerts.set("traffic", anyTA ? "caution" : "none", anyTA ? "TRAFFIC" : null);
  }

  function ownship(status) {
    return {
      lat: status && status.latitude != null ? status.latitude : null,
      lon: status && status.longitude != null ? status.longitude : null,
      altFt: status && status.elevationM != null ? status.elevationM * FEET_PER_METRE : null,
      gsKn: status && status.groundSpeedKn != null ? status.groundSpeedKn : null,
      trackDeg: status && status.courseDeg != null ? status.courseDeg : null,
      vsFpm: 0, // own vertical rate isn't in status; assume level (ZTHR still catches co-altitude)
    };
  }

  /* ============================================================= */
  /* TCAS TA classification (TA-only)                              */
  /* ============================================================= */

  /** Classify a target as "ta" | "proximate" | "other" and give its relative alt. */
  function classify(aircraft, own) {
    const relFt = aircraft.altFt != null && own.altFt != null ? aircraft.altFt - own.altFt : null;
    if (own.lat == null || own.lon == null || aircraft.lat == null || aircraft.lon == null) {
      return { cls: "other", relFt };
    }
    const range = haversineNm(own.lat, own.lon, aircraft.lat, aircraft.lon);

    if (own.altFt != null && relFt != null) {
      const [tauS, dmodNm, zthrFt] = taThresholds(own.altFt);
      const brg = bearingDeg(own.lat, own.lon, aircraft.lat, aircraft.lon);
      const closureKn = closureRateKn(own, aircraft, brg); // + = closing horizontally
      const horiz = range <= dmodNm || (closureKn > 0 && (range / closureKn) * 3600 <= tauS);
      const vCloseFpm = verticalClosingFpm(relFt, own.vsFpm, aircraft.vertRateFpm); // + = closing
      const vert =
        Math.abs(relFt) <= zthrFt || (vCloseFpm > 0 && (Math.abs(relFt) / vCloseFpm) * 60 <= tauS);
      if (horiz && vert) return { cls: "ta", relFt };
    }

    const proximate = relFt != null && range <= PROX_RANGE_NM && Math.abs(relFt) <= PROX_ALT_FT;
    return { cls: proximate ? "proximate" : "other", relFt };
  }

  function taThresholds(ownAltFt) {
    for (const row of TA_SL) if (ownAltFt < row[0]) return [row[1], row[2], row[3]];
    return [48, 1.3, 1200];
  }

  /** Horizontal closure rate (kn) along the line of sight; + = range decreasing. */
  function closureRateKn(own, aircraft, brg) {
    if (
      own.gsKn == null ||
      own.trackDeg == null ||
      aircraft.gsKn == null ||
      aircraft.trackDeg == null
    )
      return null;
    const [oe, on] = velEN(own.gsKn, own.trackDeg);
    const [te, tn] = velEN(aircraft.gsKn, aircraft.trackDeg);
    const rad = (brg * Math.PI) / 180;
    const losE = Math.sin(rad);
    const losN = Math.cos(rad);
    // range rate = (target_v − own_v)·LOS ; closure = −range rate
    return -((te - oe) * losE + (tn - on) * losN);
  }

  /** Vertical closing rate (fpm); + = altitude separation shrinking. */
  function verticalClosingFpm(relFt, ownVsFpm, targetVsFpm) {
    const dRel = (targetVsFpm || 0) - (ownVsFpm || 0); // d(relFt)/dt
    return relFt >= 0 ? -dRel : dRel;
  }

  function velEN(gsKn, trackDeg) {
    const rad = (trackDeg * Math.PI) / 180;
    return [gsKn * Math.sin(rad), gsKn * Math.cos(rad)]; // [east, north] kn
  }

  /* ============================================================= */
  /* Symbology                                                     */
  /* ============================================================= */

  function buildIcon(aircraft, cls, relFt) {
    const color = cls === "ta" ? COLOR_TA : COLOR_OTHER;
    const label = aircraft.flight || aircraft.hex.toUpperCase();
    const altTag = altLabel(aircraft.altFt, relFt);
    const vArrow =
      aircraft.vertRateFpm == null || Math.abs(aircraft.vertRateFpm) < VS_ARROW_FPM
        ? ""
        : aircraft.vertRateFpm > 0
          ? "↑"
          : "↓";

    const html =
      '<div class="tfc">' +
      symbolSvg(cls, aircraft.trackDeg, color) +
      `<div class="tfc-tag" style="color:${color}">` +
      `<span class="tfc-call">${esc(label)}</span>` +
      `<span class="tfc-alt">${altTag}${vArrow}</span>` +
      "</div></div>";

    return L.divIcon({
      className: "tfc-icon",
      html,
      iconSize: [26, 26],
      iconAnchor: [13, 13],
    });
  }

  /** The TCAS symbol: hollow diamond (other), filled diamond (proximate), amber circle (TA). */
  function symbolSvg(cls, track, color) {
    let shape;
    if (cls === "ta") {
      shape =
        '<circle cx="13" cy="13" r="11" fill="none" stroke="currentColor" stroke-width="1.4" opacity="0.55"/>' +
        '<circle cx="13" cy="13" r="7.5" fill="currentColor" stroke="#15181d" stroke-width="1.2"/>';
    } else if (cls === "proximate") {
      shape =
        '<path d="M13 4 L22 13 L13 22 L4 13 Z" fill="currentColor" stroke="#15181d" stroke-width="1.1" stroke-linejoin="round"/>';
    } else {
      shape =
        '<path d="M13 4 L22 13 L13 22 L4 13 Z" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linejoin="round"/>';
    }
    // ADS-B gives ground track — draw a short heading vector (behind the symbol).
    const vec =
      track != null
        ? `<line x1="13" y1="13" x2="13" y2="1" stroke="currentColor" stroke-width="2" ` +
          `transform="rotate(${track} 13 13)"/>`
        : "";
    return (
      `<svg class="tfc-glyph" viewBox="0 0 26 26" width="26" height="26" style="color:${color}">` +
      vec +
      shape +
      "</svg>"
    );
  }

  /** Relative altitude as ±hundreds of ft when ownship alt is known, else FL. */
  function altLabel(altFt, relFt) {
    if (altFt == null) return "";
    if (relFt == null) return "FL" + String(Math.round(altFt / 100)).padStart(3, "0");
    const hundreds = Math.round(relFt / 100);
    const sign = hundreds >= 0 ? "+" : "−"; // minus sign
    return `${sign}${String(Math.abs(hundreds)).padStart(2, "0")}`;
  }

  return { init, update };
})();

window.Traffic = Traffic;
