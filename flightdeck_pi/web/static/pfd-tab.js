/*
 * pfd-tab.js — Primary Flight Display (EADI + EHSI) for the RSX-UM7 IMU
 * ====================================================================
 * Exports window.PfdTab with the standard tab lifecycle:
 *   PfdTab.init()         — once on DOMContentLoaded (canvas + knobs + mode panel)
 *   PfdTab.onShow()       — PFD tab became visible; redraw the last frame
 *   PfdTab.onHide()       — switched away; stop drawing
 *   PfdTab.onTelemetry(t) — every WebSocket push; reads t.imu (attitude/heading),
 *                           t.status (GPS speed/altitude), t.nav (guidance),
 *                           t.selects (server-authoritative mode/knob state) and
 *                           t.fd (flight-director command bars). t.imu === null
 *                           means the IMU is disconnected — app.js hides this whole
 *                           tab, so we just blank to "NO IMU" (no mock).
 *
 * Two canvas instruments, drawn ONLY from live data (ADR-0008 honesty):
 *   EADI (#eadi-canvas) — attitude ball with the flight-director single-cue V-bar
 *     (ADR-0028) and the FMA mode strip on top, GPS ground-speed tape (left),
 *     GPS-altitude tape (right) with the ALT-SEL bug, VSI bar. The ALT + VS knobs
 *     and the active-nav data block are HTML overlays in the corners.
 *   EHSI (#ehsi-canvas) — heading-up compass, GPS-track bug, course pointer + CDI,
 *     and the VNAV/glideslope bar. The HDG + CRS knobs are HTML overlays.
 *
 * The flight director is advisory only: it draws command bars the pilot hand-flies
 * (single-cue magenta V-bar) — it never controls the aircraft. Mode/knob state is
 * server-authoritative (t.selects), so a second browser stays in sync.
 *
 * Speed and altitude are GPS-derived (not air data) and labelled GS / GPS ALT so the
 * operator is never misled.
 */

window.PfdTab = (() => {
  // Palette and drawing primitives live in pfd-draw.js (window.PfdDraw).
  const {
    WHITE,
    ORANGE,
    MAGENTA,
    GREEN,
    DIM,
    pad3: _pad3,
    roundRect: _roundRect,
    setupCanvas: _setupCanvas,
    drawBall: _drawBall,
    drawFdBars: _drawFdBars,
    drawVTape: _drawVTape,
    drawVSIbar: _drawVSIbar,
    drawHdgBug: _drawHdgBug,
    drawTrackBug: _drawTrackBug,
    drawCDI: _drawCDI,
    drawCourse: _drawCourse,
    drawVDev: _drawVDev,
    drawAltSel: _drawAltSel,
    noImu: _noImu,
  } = window.PfdDraw;

  /* ---- EADI / EHSI geometry (logical px; canvas buffer is DPR-scaled) ---- */
  // EADI is taller than the ball needs so the nav status bar gets its own bottom
  // strip below the horizon (the ball is centred at y=156, r=128 → bottom ≈ 284).
  const EADI_W = 440,
    EADI_H = 348;
  const EHSI_W = 330,
    EHSI_H = 300;

  let _eadi = null,
    _ehsi = null; // 2D contexts
  let _visible = false;
  let _live = null; // latest telemetry payload (null until first push)

  // Pilot-set bugs. Persisted so a field reboot keeps the last references.
  let _selHdg = _loadBug("pfdHdgBug", 0);
  let _selCrs = _loadBug("pfdCrsBug", 0);
  // Altitude preselect (ALT SEL): pilot-set target altitude (cyan box/bug on the tape).
  let _selAlt = _loadNum("pfdAltSel", 5000, 0, 50000);
  // Selected vertical speed (the VS knob) — the flight-director VS-mode reference (fpm).
  let _selVs = _loadNum("pfdVsSel", 0, -6000, 6000);
  // Flight-director mode-control state (mirrors the server; ADR-0028). Persisted for an
  // instant restore, then reconciled from t.selects each push.
  let _fdOn = _loadFlag("pfdFdOn", false);
  let _fdLat = _loadStr("pfdFdLat", null, ["hdg", "nav", "fms"]); // null ⇒ wings level
  let _fdVert = _loadStr("pfdFdVert", "vnav", ["alt", "vs", "vnav"]);
  // Armed vertical sub-mode from the fd block (e.g. "alt" armed while VS captures the
  // preselect). Display-only; not persisted (recomputed server-side each push).
  let _fdVertArmed = null;

  // While the pilot is dialing/toggling, don't let a telemetry echo of the server value
  // fight the local change (the same guard the bugs use).
  let _crsTouchedAt = 0;
  let _altTouchedAt = 0;
  let _hdgTouchedAt = 0;
  let _vsTouchedAt = 0;
  let _fdTouchedAt = 0;
  let _obsPostTimer = null;

  function _obsActive() {
    return !!(_live && _live.nav && _live.nav.mode === "obs");
  }

  function _postObsCourse() {
    // Re-dial the active OBS radial; ident omitted keeps the current station.
    fetch("api/flightplan/obs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ course: _selCrs }),
    }).catch(() => {
      /* display-only; a failed re-dial just keeps the old radial */
    });
  }

  function _scheduleObsPost() {
    if (_obsPostTimer) clearTimeout(_obsPostTimer);
    _obsPostTimer = setTimeout(() => {
      _obsPostTimer = null;
      _postObsCourse();
    }, 200);
  }

  // Publish a mode-control select (ALT SEL / heading / course / VS) to the backend so it
  // is server-authoritative — every client sees the same reference, and a
  // change from elsewhere flows back via telemetry. Debounced per select.
  const _selectPostTimers = {};
  function _scheduleSelectPost(path, key, getValue) {
    if (_selectPostTimers[path]) clearTimeout(_selectPostTimers[path]);
    _selectPostTimers[path] = setTimeout(() => {
      _selectPostTimers[path] = null;
      fetch("api/nav/" + path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ [key]: getValue() }),
      }).catch(() => {});
    }, 250);
  }
  function _scheduleAltSelPost() {
    _scheduleSelectPost("selected-altitude", "altFt", () => _selAlt);
  }
  function _scheduleVsPost() {
    _scheduleSelectPost("selected-vs", "vsFpm", () => _selVs);
  }

  // localStorage can throw (private mode / disabled); persistence is best-effort.
  function _storageGet(key) {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  }
  function _storageSet(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch {
      /* best-effort */
    }
  }

  function _loadBug(key, dflt) {
    const value = parseInt(_storageGet(key) ?? "", 10);
    return Number.isFinite(value) ? ((value % 360) + 360) % 360 : dflt;
  }

  function _loadFlag(key, dflt) {
    const value = _storageGet(key);
    return value == null ? dflt : value === "1";
  }

  function _loadNum(key, dflt, lo, hi) {
    const value = parseInt(_storageGet(key) ?? "", 10);
    return Number.isFinite(value) ? Math.max(lo, Math.min(hi, value)) : dflt;
  }

  // Restore an enum string, falling back to a default when absent/invalid. An empty
  // string persists as null (the "no lateral mode / wings level" state).
  function _loadStr(key, dflt, allowed) {
    const value = _storageGet(key);
    if (value === "") return null;
    return value != null && allowed.includes(value) ? value : dflt;
  }

  // FMA (flight-mode annunciator): the active lateral + vertical modes plus an "FD"
  // flag, drawn as one group centred at the top of the EADI (green while the FD is
  // engaged, dim when off). ``_fdVertArmed`` (e.g. "ALT" while VS captures) shows small
  // in white beside the vertical mode. Standard glass-cockpit convention.
  function _drawFMA(ctx) {
    const lat = _fdLat ? _fdLat.toUpperCase() : "ROLL";
    const vert = (_fdVert || "").toUpperCase();
    const col = _fdOn ? GREEN : DIM;
    const gap = 16,
      fdW = _fdOn ? 26 : 0,
      y = 11;
    ctx.save();
    ctx.textBaseline = "middle";
    ctx.font = "bold 13px 'Saira Semi Condensed', sans-serif";
    const latW = ctx.measureText(lat).width;
    const vertW = ctx.measureText(vert).width;
    // Armed vertical mode (VS capturing → "ALT" armed) shown small after the active one.
    const armed =
      _fdOn && _fdVertArmed && _fdVertArmed !== _fdVert ? _fdVertArmed.toUpperCase() : "";
    ctx.font = "bold 10px 'Saira Semi Condensed', sans-serif";
    const armedW = armed ? ctx.measureText(armed).width + 6 : 0;
    ctx.font = "bold 13px 'Saira Semi Condensed', sans-serif";
    const cells = fdW ? [latW, fdW, vertW + armedW] : [latW, vertW + armedW];
    const total = cells.reduce((sum, cell) => sum + cell, 0) + gap * (cells.length - 1);
    let x = EADI_W / 2 - total / 2;
    ctx.textAlign = "left";
    ctx.fillStyle = col;
    ctx.fillText(lat, x, y);
    x += latW + gap;
    if (fdW) {
      ctx.fillStyle = GREEN;
      _roundRect(ctx, x, 3, fdW, 16, 4);
      ctx.fill();
      ctx.fillStyle = "#06210f";
      ctx.textAlign = "center";
      ctx.fillText("FD", x + fdW / 2, y);
      ctx.textAlign = "left";
      x += fdW + gap;
    }
    ctx.fillStyle = col;
    ctx.fillText(vert, x, y);
    x += vertW;
    if (armed) {
      ctx.font = "bold 10px 'Saira Semi Condensed', sans-serif";
      ctx.fillStyle = WHITE;
      ctx.fillText(armed, x + 6, y);
    }
    ctx.restore();
  }

  const FEET_PER_METRE = 3.28084;

  function _drawEADI(im, st) {
    const ctx = _eadi;
    if (!ctx) return;
    if (im == null) {
      _noImu(ctx, EADI_W, EADI_H);
      return;
    }
    ctx.clearRect(0, 0, EADI_W, EADI_H);
    const roll = im.rollDeg || 0,
      pitch = im.pitchDeg || 0;
    _drawBall(ctx, 202, 156, 128, roll, pitch);
    // Flight-director single-cue V-bar on the ball (ADR-0028); advisory only.
    _drawFdBars(ctx, 202, 156, 128, roll, pitch, _live ? _live.fd : null);
    const gs = st ? st.groundSpeedKn : null;
    _drawVTape(ctx, 12, 46, 52, 220, gs == null ? 0 : gs, {
      px: 2.6,
      step: 10,
      major: 20,
      fmt: (value) => String(Math.max(0, Math.round(value))),
      label: "GS  kt",
      tickSide: "right",
    });
    const altFt = st && st.elevationM != null ? st.elevationM * FEET_PER_METRE : 0;
    _drawVTape(ctx, 346, 46, 64, 220, altFt, {
      px: 0.18,
      step: 100,
      major: 200,
      allowNeg: true,
      fmt: (value) => String(Math.round(value)),
      label: "GPS ALT  ft",
      tickSide: "left",
    });
    _drawAltSel(ctx, 346, 46, 64, 220, altFt, _selAlt, 0.18);
    _drawVSIbar(ctx, 414, 46, 16, 220, im.verticalSpeedFpm || 0);
    // FMA mode strip on top (lateral / vertical / FD).
    _drawFMA(ctx);
    // Honesty pill (ADR-0008/0031): drawn ONLY when it carries a caveat the pilot must
    // heed — DEGRADED fusion, or a SYNTHETIC (GPS-derived, playback) attitude that is
    // an estimate, not a measurement. Amber, centre-top, clear of the FMA cells.
    const pill = im.synthetic ? "SYNTHETIC" : im.fusionMode === "DEGRADED" ? "DEGRADED" : null;
    if (pill) {
      ctx.font = "bold 11px 'Spline Sans Mono', monospace";
      const pw = ctx.measureText(pill).width + 16;
      ctx.fillStyle = "#d99400";
      _roundRect(ctx, 202 - pw / 2, 20, pw, 18, 9);
      ctx.fill();
      ctx.fillStyle = "#fff";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(pill, 202, 29);
    }
  }

  function _drawEHSI(im) {
    const ctx = _ehsi;
    if (!ctx) return;
    if (im == null) {
      _noImu(ctx, EHSI_W, EHSI_H);
      return;
    }
    const cx = 150,
      cy = 162,
      radius = 116;
    const hdg = im.headingDeg || 0,
      trk = im.gpsTrackDeg,
      isTrue = im.headingIsTrue;
    ctx.clearRect(0, 0, EHSI_W, EHSI_H);
    // dial backing
    ctx.fillStyle = "#0c1016";
    ctx.beginPath();
    ctx.arc(cx, cy, radius + 12, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#2a313c";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(cx, cy, radius + 12, 0, Math.PI * 2);
    ctx.stroke();
    // rotating compass card (heading-up)
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate((-hdg * Math.PI) / 180);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let deg = 0; deg < 360; deg += 5) {
      const angle = ((deg - 90) * Math.PI) / 180,
        maj = deg % 10 === 0,
        outer = radius,
        i = radius - (deg % 30 === 0 ? 16 : maj ? 11 : 6);
      ctx.strokeStyle = "rgba(255,255,255,.6)";
      ctx.lineWidth = deg % 30 === 0 ? 2 : 1;
      ctx.beginPath();
      ctx.moveTo(Math.cos(angle) * i, Math.sin(angle) * i);
      ctx.lineTo(Math.cos(angle) * outer, Math.sin(angle) * outer);
      ctx.stroke();
      if (deg % 30 === 0) {
        const lr = radius - 30;
        ctx.save();
        ctx.translate(Math.cos(angle) * lr, Math.sin(angle) * lr);
        ctx.rotate((deg * Math.PI) / 180);
        ctx.fillStyle = "#fff";
        ctx.font = "bold 14px 'Spline Sans Mono', monospace";
        ctx.fillText({ 0: "N", 90: "E", 180: "S", 270: "W" }[deg] || String(deg / 10), 0, 0);
        ctx.restore();
      }
    }
    // Course pointer: with an active route it slews to the flight-plan desired
    // track and the CDI deviation bar + dots appear; otherwise it is the pilot-set
    // course bug with no deviation (ADR-0010 — needles only with a real nav source).
    const nv = _live ? _live.nav : null;
    const navOn = !!(nv && nv.active && nv.desiredTrackDeg != null);
    const isObs = !!(nv && nv.mode === "obs");
    const navColor = isObs ? GREEN : MAGENTA;
    // In OBS the course bug IS the selected radial, so draw it from _selCrs for
    // instant feedback as the pilot dials (the green CDI deviation is still the
    // real backend cross-track). Otherwise slew to the flight-plan desired track.
    const crs = isObs ? _selCrs : navOn ? nv.desiredTrackDeg : _selCrs;
    _drawCourse(ctx, crs, radius, navColor);
    if (navOn && nv.crossTrackNm != null && nv.cdiScaleNm) {
      _drawCDI(ctx, crs, nv.crossTrackNm, nv.cdiScaleNm, nv.toFrom, radius, navColor);
    }
    _drawHdgBug(ctx, _selHdg, radius);
    if (trk != null) _drawTrackBug(ctx, trk, radius);
    ctx.restore();
    // fixed lubber line + aircraft symbol
    ctx.fillStyle = WHITE;
    ctx.beginPath();
    ctx.moveTo(cx, cy - radius - 12);
    ctx.lineTo(cx - 7, cy - radius - 23);
    ctx.lineTo(cx + 7, cy - radius - 23);
    ctx.closePath();
    ctx.fill();
    ctx.save();
    ctx.translate(cx, cy);
    ctx.strokeStyle = ORANGE;
    ctx.lineWidth = 3;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(0, -16);
    ctx.lineTo(0, 18);
    ctx.moveTo(-15, 2);
    ctx.lineTo(15, 2);
    ctx.moveTo(-7, 14);
    ctx.lineTo(7, 14);
    ctx.stroke();
    ctx.restore();
    // heading box (actual heading)
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = "#0c0f14";
    ctx.strokeStyle = WHITE;
    ctx.lineWidth = 1.5;
    _roundRect(ctx, cx - 28, 4, 56, 22, 4);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = WHITE;
    ctx.font = "bold 15px 'Spline Sans Mono', monospace";
    ctx.fillText(_pad3(hdg) + (isTrue ? "T" : "M"), cx, 16);
    // VNAV / ILS glideslope vertical-deviation needle — shown only when VNAV is the
    // active vertical mode AND there is a real VNAV/GS path (never synthetic; ADR-0010).
    // Approach mode → angular glideslope ("GS"); else "VNAV".
    if (_fdVert === "vnav" && nv && nv.active && nv.vnavActive && nv.verticalDeviationFt != null) {
      const isAppr = nv.mode === "approach";
      // Diamond matches the active guidance-mode colour (green OBS, else magenta FMS/GS).
      const guideColor = nv.mode === "obs" ? GREEN : MAGENTA;
      _drawVDev(
        ctx,
        306,
        60,
        192,
        nv.verticalDeviationFt,
        isAppr ? nv.vnavScaleFt : null,
        isAppr ? "GS" : "VNAV",
        guideColor,
      );
    }
  }

  function _render() {
    if (!_visible) return;
    const im = _live ? _live.imu : null;
    const st = _live ? _live.status : null;
    _drawEADI(im, st);
    _drawEHSI(im);
  }

  /* ------------------------------------------------------------------ */
  /* Knob controls (round knobs with −/+ overlaid on the instruments)     */
  /* ------------------------------------------------------------------ */

  function _bump(which, delta) {
    if (which === "hdg") {
      _selHdg = (((_selHdg + delta) % 360) + 360) % 360;
      _storageSet("pfdHdgBug", String(_selHdg));
      _hdgTouchedAt = Date.now();
      _scheduleSelectPost("heading-bug", "hdgDeg", () => _selHdg); // sync to backend
    } else if (which === "alt") {
      // Altitude preselect steps in 100 ft (a tap); the hold-ramp gives 500/1000.
      _selAlt = Math.max(0, Math.min(50000, _selAlt + delta * 100));
      _storageSet("pfdAltSel", String(_selAlt));
      _altTouchedAt = Date.now();
      _scheduleAltSelPost(); // publish ALT SEL to the backend
    } else if (which === "vs") {
      // Selected vertical speed steps in 100 fpm (a tap); the hold-ramp gives 500/1000.
      _selVs = Math.max(-6000, Math.min(6000, _selVs + delta * 100));
      _storageSet("pfdVsSel", String(_selVs));
      _vsTouchedAt = Date.now();
      _scheduleVsPost(); // the FD VS-mode reference (server-authoritative)
    } else {
      _selCrs = (((_selCrs + delta) % 360) + 360) % 360;
      _storageSet("pfdCrsBug", String(_selCrs));
      _crsTouchedAt = Date.now();
      _scheduleSelectPost("course-bug", "crsDeg", () => _selCrs);
      // When OBS/NAV is engaged the course bug IS the radial: push it to the backend
      // (debounced) so the green needle recomputes from the new course.
      if (_obsActive()) _scheduleObsPost();
    }
    _syncBugLabels();
    // Knob references are local; redraw immediately even between telemetry pushes.
    const im = _live ? _live.imu : null;
    const st = _live ? _live.status : null;
    if (_visible && im != null) {
      if (which === "alt" || which === "vs")
        _drawEADI(im, st); // vertical refs live on the EADI
      else _drawEHSI(im);
    }
  }

  // In FMS the course is slaved to the active leg's desired track, so the CRS
  // readout shows DTK (not the local bug); otherwise it shows the dialed bug.
  function _syncBugLabels() {
    const hdgEl = document.getElementById("pfd-hdg-val");
    if (hdgEl) hdgEl.textContent = _pad3(_selHdg);
    const crsEl = document.getElementById("pfd-crs-val");
    if (crsEl) {
      const nv = _live ? _live.nav : null;
      const fms = !!(nv && nv.active && nv.mode !== "obs" && nv.desiredTrackDeg != null);
      crsEl.textContent = _pad3(fms ? nv.desiredTrackDeg : _selCrs);
    }
    const altEl = document.getElementById("pfd-alt-val");
    if (altEl) altEl.textContent = String(_selAlt);
    const vsEl = document.getElementById("pfd-vs-val");
    if (vsEl) vsEl.textContent = (_selVs > 0 ? "+" : "") + String(_selVs);
  }

  // Press-and-hold acceleration: a tap is one step; holding ramps the step (1→5→10) so a
  // large heading/altitude/VS change takes a moment, not a hundred taps.
  function _wireHold(btn) {
    const bug = btn.dataset.bug;
    const dir = parseInt(btn.dataset.delta, 10) < 0 ? -1 : 1;
    let delay = null,
      ramp = null,
      held = 0;
    const stop = () => {
      clearTimeout(delay);
      clearInterval(ramp);
      delay = ramp = null;
      held = 0;
    };
    btn.addEventListener("pointerdown", (e) => {
      if (btn.disabled) return;
      _bump(bug, dir); // immediate step (a plain tap)
      delay = setTimeout(() => {
        // then, if still held, repeat + accelerate
        ramp = setInterval(() => {
          held += 1;
          const step = held > 12 ? 10 : held > 5 ? 5 : 1;
          _bump(bug, dir * step);
        }, 90);
      }, 350);
      if (btn.setPointerCapture) btn.setPointerCapture(e.pointerId);
      e.preventDefault();
    });
    ["pointerup", "pointerleave", "pointercancel"].forEach((ev) => btn.addEventListener(ev, stop));
  }

  function _wireKnobs() {
    document.querySelectorAll(".pfd-wrap [data-bug]").forEach((btn) => _wireHold(btn));
    _syncBugLabels();
  }

  /* ------------------------------------------------------------------ */
  /* Flight-director mode-control panel (ADR-0028)                        */
  /* ------------------------------------------------------------------ */
  // Lateral: HDG (steer the heading bug) / NAV (green OBS needles, course bug = radial) /
  // FMS (magenta flight-plan needles). Vertical: VNAV / ALT / VS. FD = master. NAV/FMS
  // switch the flight-plan source via obs/resume AND record the FD lateral mode; the
  // backend is the source of truth and the next /ws push confirms the real state.

  function _wireModePanel() {
    document.querySelectorAll("#fd-panel [data-fd-lat]").forEach((btn) => {
      btn.addEventListener("click", () => _setLateral(btn.dataset.fdLat));
    });
    document.querySelectorAll("#fd-panel [data-fd-vert]").forEach((btn) => {
      btn.addEventListener("click", () => _setVertical(btn.dataset.fdVert));
    });
    const master = document.getElementById("fd-master");
    if (master) master.addEventListener("click", () => _toggleFd());
  }

  function _postFd(path, body) {
    fetch("api/nav/" + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).catch(() => {
      /* display-only; the next push resyncs */
    });
  }

  function _toggleFd() {
    _fdOn = !_fdOn;
    _storageSet("pfdFdOn", _fdOn ? "1" : "0");
    _fdTouchedAt = Date.now();
    _postFd("fd", { on: _fdOn });
    _updateModePanel();
    _render();
  }

  function _setLateral(mode) {
    // Pressing the active lateral mode again turns it off (wings level).
    const next = _fdLat === mode ? null : mode;
    _fdLat = next;
    _storageSet("pfdFdLat", next || "");
    _fdTouchedAt = Date.now();
    if (next === "nav") {
      // Seed the OBS radial with the track we were flying so the green needle starts
      // aligned; engage OBS to the active "TO" waypoint (backend resolves the station).
      const nv = _live ? _live.nav : null;
      if (nv && nv.desiredTrackDeg != null) {
        _selCrs = ((Math.round(nv.desiredTrackDeg) % 360) + 360) % 360;
        _storageSet("pfdCrsBug", String(_selCrs));
        _crsTouchedAt = Date.now();
      }
      fetch("api/flightplan/obs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ course: _selCrs }),
      }).catch(() => {});
    } else if (next === "fms") {
      fetch("api/flightplan/resume", { method: "POST" }).catch(() => {});
    }
    _postFd("lateral-mode", { mode: next });
    _syncBugLabels();
    _updateModePanel();
    _render();
  }

  function _setVertical(mode) {
    _fdVert = mode;
    _storageSet("pfdFdVert", mode);
    _fdTouchedAt = Date.now();
    _postFd("vertical-mode", { mode });
    _updateModePanel();
    _render(); // VNAV bar shows/hides with the vertical mode
  }

  // Reflect the current FD state on the buttons + the wrapper (NAV → green accents).
  function _updateModePanel() {
    const hasPlan = !!(_live && _live.nav && _live.nav.active);
    const isObs = !!(_live && _live.nav && _live.nav.mode === "obs");
    document.querySelectorAll("#fd-panel [data-fd-lat]").forEach((btn) => {
      btn.classList.toggle("is-active", _fdLat === btn.dataset.fdLat && _fdOn === true);
      btn.classList.toggle("is-armed", _fdLat === btn.dataset.fdLat && !_fdOn);
      // NAV/FMS need a route (a "TO" waypoint); HDG is always available.
      if (btn.dataset.fdLat !== "hdg") btn.disabled = !hasPlan;
    });
    document.querySelectorAll("#fd-panel [data-fd-vert]").forEach((btn) => {
      btn.classList.toggle("is-active", _fdVert === btn.dataset.fdVert && _fdOn === true);
      btn.classList.toggle("is-armed", _fdVert === btn.dataset.fdVert && !_fdOn);
    });
    const master = document.getElementById("fd-master");
    if (master) {
      master.classList.toggle("is-active", _fdOn);
      master.setAttribute("aria-pressed", String(_fdOn));
    }
    // FMS locks the course knob to the flight plan; NAV / HDG / no-plan free it.
    const fmsLock = hasPlan && !isObs && _fdLat === "fms";
    const crsKnob = document.querySelector(".knob-crs");
    if (crsKnob) crsKnob.classList.toggle("is-locked", fmsLock);
    document.querySelectorAll('.knob-crs [data-bug="crs"]').forEach((btn) => {
      btn.disabled = fmsLock;
    });
    // NAV/OBS → course references go green to match the green needles.
    const wrap = document.querySelector(".pfd-wrap");
    if (wrap) wrap.classList.toggle("is-nav", isObs);
  }

  /* ------------------------------------------------------------------ */
  /* Public API                                                          */
  /* ------------------------------------------------------------------ */

  function init() {
    _eadi = _setupCanvas("eadi-canvas", EADI_W, EADI_H);
    _ehsi = _setupCanvas("ehsi-canvas", EHSI_W, EHSI_H);
    _wireKnobs();
    _wireModePanel();
    _updateModePanel();
    // Seed the backend with the restored mode/knob state so a reload keeps them.
    _scheduleAltSelPost();
    _scheduleVsPost();
    _postFd("fd", { on: _fdOn });
    _postFd("vertical-mode", { mode: _fdVert });
    if (_fdLat) _postFd("lateral-mode", { mode: _fdLat });
    // Re-scale the canvas buffers if the device-pixel-ratio changes (e.g. the window
    // moved to a different-density monitor), otherwise the PFD stays blurry until reload.
    window.addEventListener("resize", () => {
      _eadi = _setupCanvas("eadi-canvas", EADI_W, EADI_H);
      _ehsi = _setupCanvas("ehsi-canvas", EHSI_W, EHSI_H);
      if (_visible) _render();
    });
  }

  function onShow() {
    _visible = true;
    _render();
  }

  function onHide() {
    _visible = false;
  }

  function onTelemetry(t) {
    _live = t;
    // Adopt the server-authoritative selects (ALT SEL / heading / course / VS + FD modes)
    // another browser may have set — so a remote "knob" change shows here.
    // Skip a select the pilot is actively dialing (guarded by the touch timestamps).
    const sel = t ? t.selects : null;
    if (sel) {
      if (sel.altFt != null && Date.now() - _altTouchedAt > 1500 && sel.altFt !== _selAlt) {
        _selAlt = sel.altFt;
        _storageSet("pfdAltSel", String(_selAlt));
      }
      if (sel.hdgDeg != null && Date.now() - _hdgTouchedAt > 1500) {
        const hdg = ((Math.round(sel.hdgDeg) % 360) + 360) % 360;
        if (hdg !== _selHdg) {
          _selHdg = hdg;
          _storageSet("pfdHdgBug", String(_selHdg));
        }
      }
      if (sel.crsDeg != null && Date.now() - _crsTouchedAt > 1500) {
        const crs = ((Math.round(sel.crsDeg) % 360) + 360) % 360;
        if (crs !== _selCrs) {
          _selCrs = crs;
          _storageSet("pfdCrsBug", String(_selCrs));
        }
      }
      if (sel.vsFpm != null && Date.now() - _vsTouchedAt > 1500 && sel.vsFpm !== _selVs) {
        _selVs = sel.vsFpm;
        _storageSet("pfdVsSel", String(_selVs));
      }
      // FD master + lateral/vertical modes (discrete; a short guard avoids fighting a click).
      if (Date.now() - _fdTouchedAt > 1000) {
        if (typeof sel.fdOn === "boolean") {
          _fdOn = sel.fdOn;
          _storageSet("pfdFdOn", _fdOn ? "1" : "0");
        }
        if (sel.lateralMode !== undefined) {
          _fdLat = sel.lateralMode;
          _storageSet("pfdFdLat", _fdLat || "");
        }
        if (sel.verticalMode) {
          _fdVert = sel.verticalMode;
          _storageSet("pfdFdVert", _fdVert);
        }
      }
    }
    // Armed vertical sub-mode (VS arms ALT) — always adopt from the live fd block.
    _fdVertArmed = t && t.fd ? t.fd.verticalArmed || null : null;
    // Adopt the live OBS radial into the course bug when the pilot isn't actively
    // dialing — keeps a reload / second browser aligned with the engaged radial.
    const nv = t ? t.nav : null;
    if (nv && nv.mode === "obs" && nv.obsCourseDeg != null && Date.now() - _crsTouchedAt > 1500) {
      const crs = ((Math.round(nv.obsCourseDeg) % 360) + 360) % 360;
      if (crs !== _selCrs) {
        _selCrs = crs;
        _storageSet("pfdCrsBug", String(_selCrs));
      }
    }
    _updateModePanel();
    _syncBugLabels(); // CRS readout tracks DTK live while in FMS
    _updateNavStrip();
    if (_visible) _render();
  }

  /* Active-nav data block on the EADI (TO / DTK / DIS / ETE / phase / VNAV). */
  function _fmtEte(sec) {
    const mins = Math.floor(sec / 60),
      secs = Math.round(sec % 60);
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  function _updateNavStrip() {
    const strip = document.getElementById("pfd-nav");
    if (!strip) return;
    const nv = _live ? _live.nav : null;
    if (!nv || !nv.active) {
      strip.hidden = true;
      strip.innerHTML = "";
      return;
    }
    const dist = nv.distanceNm != null ? nv.distanceNm.toFixed(1) + " nm" : "—";
    const dtk = nv.desiredTrackDeg != null ? _pad3(nv.desiredTrackDeg) + "°" : "—";
    const ete = nv.eteSec != null ? _fmtEte(nv.eteSec) : "—";
    const ph = nv.phase ? `${nv.phase} ±${(nv.cdiScaleNm || 0).toFixed(1)}` : "";
    // The vertical-deviation diamond on the EADI is enough — no numeric VNAV readout.
    strip.innerHTML =
      `<span class="pn-to">→ ${esc(nv.toWaypoint)}</span>` +
      `<span>DTK ${dtk}</span><span>${dist}</span><span>ETE ${ete}</span>` +
      `<span class="pn-ph">${ph}</span>`;
    strip.hidden = false;
  }

  return { init, onShow, onHide, onTelemetry };
})();
