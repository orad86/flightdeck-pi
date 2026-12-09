/*
 * flightplan-tab.js — FMS-style Flight Plan (LEGS) page
 * ====================================================
 * Exports window.FlightPlanTab with the standard tab lifecycle:
 *   FlightPlanTab.init()         — once on DOMContentLoaded (load navdata, wire DOM)
 *   FlightPlanTab.onShow()       — tab became visible (refresh nearest/active)
 *   FlightPlanTab.onHide()       — switched away
 *   FlightPlanTab.onTelemetry(t) — every /ws push; reads t.nav (active plan + guidance)
 *                                  and t.status (present position, ground speed)
 *
 * The page is a real FMS LEGS page in an EFB-hybrid look: a leg ribbon over an
 * editable waypoint list with DTK / DIS / ALT columns. Editing builds a
 * *modified* plan (amber MOD banner) that is not flown until EXEC commits it via
 * PUT /api/flightplan — the backend is the single source of truth and drives the
 * PFD needles + map route from the nav telemetry.
 *
 * The same REST surface this UI calls (/api/flightplan, /api/flightplans,
 * /api/navdb) is what an AI agent uses, so there is exactly one command path.
 */

window.FlightPlanTab = (() => {
  // navdata loaded once (airports + navaids + waypoints) plus user waypoints.
  let _db = [];
  // The working/editor plan: array of {ident,lat,lon,targetAltFt,altType,kind}.
  let _edit = [];
  let _mod = false; // editor differs from the active plan (pending EXEC)
  let _nav = null; // latest t.nav (active plan + guidance), or null
  let _status = null; // latest t.status (position, ground speed)
  let _dirMode = false; // next search pick engages Direct-To instead of append
  // The destination airport removed when an approach was appended (req 4). Kept so
  // deleting the approach coordinates restores the original airport waypoint. Lost on
  // a full page reload — restoration is then best-effort (the airport ident is gone).
  let _stashedDest = null;
  let _panelKey = null; // which function key owns the open pop-over (for toggle-to-close)

  /* ----------------------------------------------------------------- math */
  const rad = (degrees) => (degrees * Math.PI) / 180;

  // Point-object wrappers over the shared great-circle helpers (geo.js).
  const bearing = (from, to) => bearingDeg(from.lat, from.lon, to.lat, to.lon);
  const distNm = (from, to) => haversineNm(from.lat, from.lon, to.lat, to.lon);

  /* ------------------------------------------------------------ alt parse */
  // "5000" → at 5000 · "FL090" → at 9000 · "5000A" → above · "4000B" → below.
  function parseAlt(text) {
    const upper = (text || "").trim().toUpperCase();
    if (!upper) return { targetAltFt: null, altType: "at" };
    let altType = "at";
    let body = upper;
    if (body.endsWith("A")) {
      altType = "above";
      body = body.slice(0, -1);
    } else if (body.endsWith("B")) {
      altType = "below";
      body = body.slice(0, -1);
    }
    let digits = body;
    let mult = 1;
    if (body.startsWith("FL")) {
      digits = body.slice(2);
      mult = 100;
    }
    // Require a pure integer: parseInt is too lenient ("5000xyz" → 5000), which
    // would silently accept a typo as a valid altitude.
    if (!/^\d+$/.test(digits)) return { targetAltFt: null, altType: "at" };
    return { targetAltFt: parseInt(digits, 10) * mult, altType };
  }
  function fmtAlt(ft, altType) {
    if (ft == null) return "";
    const base =
      ft >= 18000 ? "FL" + String(Math.round(ft / 100)).padStart(3, "0") : String(Math.round(ft));
    return base + (altType === "above" ? "A" : altType === "below" ? "B" : "");
  }

  /* --------------------------------------------------------- data loading */
  async function loadDb() {
    const files = ["navdata/airports.json", "navdata/navaids.json", "navdata/waypoints.json"];
    const out = [];
    for (const url of files) {
      try {
        const res = await fetch(url);
        if (res.ok) for (const rec of await res.json()) out.push(rec);
      } catch {
        /* offline-safe: a missing file just narrows search */
      }
    }
    // User waypoints from the Map tab's persisted objects.
    try {
      const res = await fetch("api/objects");
      if (res.ok) {
        const objs = (await res.json()).objects || [];
        for (const obj of objs) {
          if (obj.kind === "waypoint" && obj.lat != null && obj.lon != null) {
            out.push({
              ident: (obj.name || "USER").toUpperCase(),
              lat: obj.lat,
              lon: obj.lon,
              kind: "user",
            });
          }
        }
      }
    } catch {
      /* user waypoints are optional */
    }
    _db = out;
  }

  function search(query, limit = 8) {
    const needle = query.trim().toUpperCase();
    if (!needle) return [];
    const hits = [];
    for (const rec of _db) {
      const pos = rec.ident.indexOf(needle);
      if (pos < 0) continue;
      hits.push([rec.ident === needle ? 0 : pos === 0 ? 1 : 2, rec]);
    }
    hits.sort((a, b) => a[0] - b[0] || a[1].ident.localeCompare(b[1].ident));
    return hits.slice(0, limit).map((hit) => hit[1]);
  }

  /* ----------------------------------------------------------- glyph/kind */
  const GLYPH = { airport: "✈", navaid: "◈", ifr: "◈", vfr: "△", user: "◇" };
  const glyph = (k) => GLYPH[k] || "○";

  /* ------------------------------------------------------------- REST I/O */
  async function putActive() {
    // An approach is present when any point is an approach fix (the picker replaces
    // the destination airport with the procedure's fixes — req 4); flag it so the
    // backend activates in approach mode. Reading the fixes (not _stashedDest) keeps
    // this correct even after a page reload, where the client-side stash is gone.
    const approach = _edit.some((point) => point.kind === "approach");
    const body = {
      points: _edit.map((point) => ({ ...point })),
      active: true,
      activeLeg: 1,
      approach,
    };
    const res = await fetch("api/flightplan", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (res.ok) {
      _mod = false;
      render();
    } else {
      const e = await res.json().catch(() => ({}));
      window.alert("Activate failed: " + (e.detail || res.status));
    }
  }
  async function clearActive() {
    await fetch("api/flightplan", { method: "DELETE" });
    _edit = [];
    _mod = false;
    render();
  }
  async function directTo(ident) {
    const res = await fetch("api/flightplan/direct-to", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ident }),
    });
    if (!res.ok) {
      const e = await res.json().catch(() => ({}));
      window.alert("Direct-To failed: " + (e.detail || res.status));
      return;
    }
    // Adopt the resulting plan into the editor so the list reflects it.
    const plan = await res.json();
    _edit = plan.points.map(toEdit);
    _mod = false;
    render();
  }
  const toEdit = (point) => ({
    ident: point.ident,
    lat: point.lat,
    lon: point.lon,
    // Accept both altitude keys: /api/flightplan points carry `targetAltFt`, but the live
    // telemetry `nav.route` legs carry `altFt` — reading only the former blanked the altitude
    // column when another client changed the plan and the tab adopted it via telemetry.
    targetAltFt: point.targetAltFt ?? point.altFt ?? null,
    altType: point.altType || "at",
    kind: point.kind || null,
    vnavRate: point.vnavRate ?? null,
  });

  /* ---------------------------------------------------------- editor ops */
  // VNAV rate defaults + bounds (match the backend VProfile + its accepted ranges).
  const DEFAULT_DESCENT_DEG = 3.0,
    DEFAULT_CLIMB_FPM = 750;

  function addPoint(rec, alt) {
    const altSpec = alt || { targetAltFt: null, altType: "at" };
    _edit.push({
      ident: rec.ident,
      lat: rec.lat,
      lon: rec.lon,
      targetAltFt: altSpec.targetAltFt,
      altType: altSpec.altType,
      kind: rec.kind || null,
      vnavRate: null,
    });
    _mod = true;
    render();
  }
  function removeAt(i) {
    _edit.splice(i, 1);
    restoreDest();
    _mod = true;
    render();
  }
  function setAlt(i, text) {
    _edit[i] = { ..._edit[i], ...parseAlt(text) };
    _mod = true;
    render();
  }

  // Describe the altitude change on the leg into point i (or null when it's level /
  // an endpoint lacks a constraint): its direction and the rate to show in the cell.
  function legChange(i) {
    if (i < 1) return null;
    const a0 = _edit[i - 1].targetAltFt,
      a1 = _edit[i].targetAltFt;
    if (a0 == null || a1 == null || a1 === a0) return null;
    const desc = a1 < a0;
    const rate =
      _edit[i].vnavRate != null
        ? _edit[i].vnavRate
        : desc
          ? DEFAULT_DESCENT_DEG
          : DEFAULT_CLIMB_FPM;
    return { desc, rate };
  }
  // Set (or clear, when blank/invalid) the per-leg VNAV rate, clamped to the standard
  // range for its direction (descent 2.5-4°, climb 200-3000 fpm).
  function setRate(i, text) {
    const chg = legChange(i);
    let value = parseFloat((text || "").trim());
    if (!Number.isFinite(value) || !chg) value = null;
    else if (chg.desc) value = Math.max(2.5, Math.min(4, value));
    else value = Math.round(Math.max(200, Math.min(3000, value)));
    _edit[i] = { ..._edit[i], vnavRate: value };
    _mod = true;
    render();
  }

  const hasApproach = () => _edit.some((point) => point.kind === "approach");

  // Index of the destination airport (the last airport in the route).
  function lastAirportIdx() {
    for (let i = _edit.length - 1; i >= 0; i--) if (_edit[i].kind === "airport") return i;
    return -1;
  }
  // The row that carries the APPR ▾ affordance: the last approach fix when an approach
  // is loaded, otherwise the destination airport — but only when it is a real
  // destination (index > 0), never a lone departure airport (req 3).
  function apprHostIdx() {
    if (hasApproach()) {
      for (let i = _edit.length - 1; i >= 0; i--) if (_edit[i].kind === "approach") return i;
    }
    const ai = lastAirportIdx();
    return ai > 0 ? ai : -1;
  }
  // The airport an approach belongs to: the stashed destination if one was replaced,
  // else the current destination airport.
  function apprAirportIdent() {
    if (_stashedDest) return _stashedDest.ident;
    const ai = lastAirportIdx();
    return ai > 0 ? _edit[ai].ident : null;
  }
  // When the last approach fix has been removed, bring the original destination
  // airport back (req 4). Best-effort: after a page reload the stash is empty and the
  // airport ident is gone, so nothing is restored.
  function restoreDest() {
    if (hasApproach() || !_stashedDest) return;
    _edit.push(_stashedDest);
    _stashedDest = null;
  }
  // Replace the destination airport with an approach procedure's fixes (req 4). The
  // airport waypoint is removed and stashed; picking a different approach swaps the
  // fix tail in place. So the route ends at the runway threshold, not the airport.
  async function addApproach(id) {
    const res = await fetch("api/routes/" + encodeURIComponent(id));
    if (!res.ok) {
      window.alert("Approach load failed: " + res.status);
      return;
    }
    const doc = await res.json();
    const pts = (doc.points || []).map((point) => ({
      ident: point.ident,
      lat: point.lat,
      lon: point.lon,
      targetAltFt: point.altFt ?? null,
      altType: point.altType || "at",
      kind: "approach",
    }));
    const fa = _edit.findIndex((point) => point.kind === "approach");
    if (fa >= 0) {
      _edit = _edit.slice(0, fa).concat(pts); // swap: replace the existing approach tail
    } else {
      const ai = lastAirportIdx();
      if (ai <= 0) {
        window.alert("Add a destination airport first.");
        return;
      }
      _stashedDest = _edit[ai]; // remember it so removal can restore it
      _edit = _edit.slice(0, ai).concat(pts); // drop the airport, append the fixes
    }
    _mod = true;
    hidePanel();
    render();
  }
  function removeApproach() {
    const fa = _edit.findIndex((point) => point.kind === "approach");
    if (fa < 0) return;
    _edit = _edit.slice(0, fa);
    restoreDest();
    _mod = true;
    render();
  }
  // Approach picker: the bundled approaches whose airport matches, plus a "remove"
  // when one is already loaded.
  async function openApproachPicker(airportIdent) {
    const data = await fetch("api/routes")
      .then((x) => (x.ok ? x.json() : { routes: [] }))
      .catch(() => ({ routes: [] }));
    const list = (data.routes || []).filter(
      (x) =>
        x.type === "approach" &&
        String(x.airport || "").toUpperCase() === String(airportIdent).toUpperCase(),
    );
    const hasAppr = hasApproach();
    if (!list.length && !hasAppr) {
      showPanel("Approach", `<div class='fpl-pmsg'>No approaches for ${esc(airportIdent)}.</div>`);
      return;
    }
    let html =
      `<ul class="fpl-load-list">` +
      list
        .map(
          (x) =>
            `<li><span class="fpl-load-name">${esc(x.name)}</span>` +
            `<span class="fpl-load-sub">${x.runway ? "RW" + esc(x.runway) : ""} · ${x.count} pts</span>` +
            `<button class="fpl-mini" data-appr="${esc(x.id)}">ADD</button></li>`,
        )
        .join("") +
      `</ul>`;
    if (list.length)
      html += `<div class='fpl-pmsg'>Illustrative routes, not AIP. Never fly them.</div>`;
    if (hasAppr)
      html += `<button class="fpl-mini danger" data-appr-rm="1">Remove approach</button>`;
    showPanel("Approach · " + airportIdent, html);
    const panel = el("fpl-panel");
    panel
      .querySelectorAll("[data-appr]")
      .forEach((btn) => btn.addEventListener("click", () => addApproach(btn.dataset.appr)));
    const rm = panel.querySelector("[data-appr-rm]");
    if (rm)
      rm.addEventListener("click", () => {
        removeApproach();
        hidePanel();
      });
  }

  /* --------------------------------------------------------------- render */
  function render() {
    renderExec();
    renderRows();
  }

  // "Activate changes" shows only while the editor differs from the flown plan.
  function renderExec() {
    const exec = el("fpl-exec");
    if (exec) exec.hidden = !_mod;
  }

  const FEET_PER_NM = 6076.12; // matches navigation._FEET_PER_NM
  const PLAN_SPEED_KN = 120; // nominal speed to pace a TOC preview before there's a fix

  // TOC/TOD for the *visible* editor route, using the same geometry as the backend
  // vnav_markers() (a preview so they show while planning, before activation/fix).
  // Each leg's own vnavRate override wins over the default, exactly as the backend
  // does. A TOC needs a speed to pace the climb — live ground speed, else a plan speed.
  function computeMarkers(edit) {
    const gs = _status && _status.groundSpeedKn > 1 ? _status.groundSpeedKn : PLAN_SPEED_KN;
    const out = [];
    for (let i = 1; i < edit.length; i++) {
      const a0 = edit[i - 1].targetAltFt,
        a1 = edit[i].targetAltFt;
      if (a0 == null || a1 == null) continue;
      const legNm = distNm(edit[i - 1], edit[i]);
      if (legNm <= 0) continue;
      const rate = edit[i].vnavRate;
      if (a1 < a0) {
        const angle = rate != null ? rate : DEFAULT_DESCENT_DEG;
        const along = legNm - (a0 - a1) / (FEET_PER_NM * Math.tan(rad(angle)));
        if (along > 0 && along < legNm)
          out.push({ kind: "tod", legIndex: i, disFromPrevNm: along, altFt: a0 });
      } else if (a1 > a0) {
        const along = ((a1 - a0) / (rate != null ? rate : DEFAULT_CLIMB_FPM)) * (gs / 60);
        if (along > 0 && along < legNm)
          out.push({ kind: "toc", legIndex: i, disFromPrevNm: along, altFt: a1 });
      }
    }
    return out;
  }

  // The TOC/TOD markers to interleave, grouped by the leg they sit on. When the plan
  // is active and un-edited the authoritative telemetry markers (the flown VNAV path)
  // are used; otherwise the editor route is previewed client-side (same geometry).
  function markersByLeg() {
    const byLeg = {};
    const fromTelem =
      !_mod && _nav && _nav.active && Array.isArray(_nav.vnavMarkers) && _nav.vnavMarkers.length;
    const markers = fromTelem ? _nav.vnavMarkers : computeMarkers(_edit);
    for (const marker of markers)
      (byLeg[marker.legIndex] || (byLeg[marker.legIndex] = [])).push(marker);
    for (const k in byLeg) byLeg[k].sort((a, b) => a.disFromPrevNm - b.disFromPrevNm);
    return byLeg;
  }

  // Index of the active "TO" waypoint within the editor, when not MOD.
  function activeIdx() {
    if (_mod || !_nav || !_nav.active || _nav.activeLeg == null) return -1;
    return _nav.activeLeg; // active leg points[leg-1]->points[leg]; TO is points[leg]
  }

  // A cheap signature of everything that changes the table STRUCTURE (idents, alt,
  // kind, active leg, and which TOC/TOD markers are present) — but NOT the per-tick
  // live distance or the along-leg drift of a marker. Used to decide whether to rebuild.
  let _rowsSig = "";
  function rowsSig() {
    const wp = _edit
      .map(
        (point) =>
          `${point.ident}~${point.targetAltFt ?? ""}~${point.altType}~${point.kind || ""}~${point.vnavRate ?? ""}`,
      )
      .join("|");
    const byLeg = markersByLeg();
    const mk = Object.keys(byLeg)
      .sort()
      .map((k) => k + ":" + byLeg[k].map((marker) => marker.kind).join(""))
      .join(",");
    return wp + "#" + activeIdx() + "@" + mk;
  }

  function renderRows() {
    const body = el("fpl-rows");
    if (!body) return;
    const sig = rowsSig();
    // The table is re-rendered on every /ws tick. Rebuilding innerHTML each time
    // destroyed the altitude <input> mid-edit (why edits "wouldn't stick") and the
    // action buttons under the finger. Rebuild ONLY when the structure changed, and
    // never while an altitude field is focused — otherwise just refresh live cells.
    if (sig === _rowsSig) {
      updateLiveCells();
      return;
    }
    const active = document.activeElement;
    if (
      active &&
      active.classList &&
      (active.classList.contains("fpl-alt-in") || active.classList.contains("fpl-rate-in"))
    )
      return;
    _rowsSig = sig;

    const hostIdx = apprHostIdx();
    const hostAirport = apprAirportIdent();
    const byLeg = markersByLeg();
    const act = activeIdx();
    body.innerHTML = "";
    _edit.forEach((point, i) => {
      // TOC/TOD markers on the leg *into* this waypoint render just above it.
      for (let ord = 0; ord < (byLeg[i] || []).length; ord++) {
        body.appendChild(markerRow(byLeg[i][ord], i, ord));
      }
      const prev = i > 0 ? _edit[i - 1] : null;
      const dtk = prev ? Math.round(bearing(prev, point)) : null;
      const dis = prev ? distNm(prev, point) : null;
      const tag =
        i === 0
          ? '<span class="fpl-tag">orig</span>'
          : point.kind === "approach"
            ? '<span class="fpl-tag appr">appr</span>'
            : i === _edit.length - 1
              ? '<span class="fpl-tag">dest</span>'
              : "";
      // A per-leg VNAV rate selector shows only on an altitude-change row: a descent
      // angle (°) when going down, a climb rate (fpm) when going up (req: per-alt-change).
      const chg = legChange(i);
      const rateCell = chg
        ? `<input class="fpl-rate-in" value="${chg.rate}" inputmode="decimal"` +
          ` title="${chg.desc ? "Descent angle (deg)" : "Climb rate (fpm)"}"` +
          ` aria-label="VNAV ${chg.desc ? "descent angle" : "climb rate"} into ${esc(point.ident)}" />` +
          `<span class="fpl-rate-u">${chg.desc ? "°" : "fpm"}</span>`
        : "";
      const tr = document.createElement("tr");
      tr.dataset.wp = String(i);
      if (act === i) tr.className = "is-to";
      tr.innerHTML =
        `<td class="fpl-wp"><span class="fpl-glyph">${glyph(point.kind)}</span>${esc(point.ident)}${tag}</td>` +
        `<td class="num">${dtk == null ? "—" : String(dtk).padStart(3, "0") + "°"}</td>` +
        `<td class="num fpl-dis">${dis == null ? "—" : dis.toFixed(1)}</td>` +
        `<td class="fpl-alt"><input class="fpl-alt-in" value="${esc(fmtAlt(point.targetAltFt, point.altType))}" placeholder="—" aria-label="Altitude ${esc(point.ident)}" />${rateCell}</td>` +
        `<td class="fpl-act">` +
        (i === hostIdx
          ? `<button class="fpl-appr" data-act="appr" title="Select approach">APPR ▾</button>`
          : "") +
        `<button class="fpl-mini" data-act="dir" title="Direct-To">D→</button>` +
        `<button class="fpl-mini danger" data-act="rm" title="Remove" aria-label="Remove">${Icons.html("close")}</button>` +
        `</td>`;
      const input = tr.querySelector(".fpl-alt-in");
      input.addEventListener("change", () => setAlt(i, input.value));
      const rateInput = tr.querySelector(".fpl-rate-in");
      if (rateInput) rateInput.addEventListener("change", () => setRate(i, rateInput.value));
      tr.querySelector('[data-act="rm"]').addEventListener("click", () => removeAt(i));
      tr.querySelector('[data-act="dir"]').addEventListener("click", () => directTo(point.ident));
      const appr = tr.querySelector('[data-act="appr"]');
      if (appr) appr.addEventListener("click", () => openApproachPicker(hostAirport));
      body.appendChild(tr);
    });
    updateLiveCells();
  }

  // A read-only Top-of-Climb / Top-of-Descent row (no edit/delete/approach controls).
  // It reflects the VNAV glidepath the backend computes; the operator cannot move it.
  function markerRow(marker, legIndex, ord) {
    const label = marker.kind === "toc" ? "T/C" : "T/D";
    const tr = document.createElement("tr");
    tr.className = "fpl-vnav-mark";
    tr.dataset.mark = String(legIndex);
    tr.dataset.markOrd = String(ord);
    tr.innerHTML =
      `<td class="fpl-wp"><span class="fpl-glyph">◇</span><span class="fpl-mark-id">${label}</span></td>` +
      `<td class="num">—</td>` +
      `<td class="num fpl-dis">${marker.disFromPrevNm.toFixed(1)}</td>` +
      `<td class="fpl-alt">${fmtAlt(marker.altFt, "at")}</td>` +
      `<td class="fpl-act"></td>`;
    return tr;
  }

  // Refresh only the live cells each tick — never touches the inputs/buttons, so an
  // in-progress edit is never interrupted. The active leg's DIS counts down from the
  // live distance-to-waypoint (req 2); TOC markers drift along their leg with ground
  // speed, so their DIS is refreshed too.
  function updateLiveCells() {
    const body = el("fpl-rows");
    if (!body) return;
    const act = activeIdx();
    const liveRemain = _nav && _nav.active && _nav.distanceNm != null ? _nav.distanceNm : null;
    const byLeg = markersByLeg();
    body.querySelectorAll("tr[data-mark]").forEach((tr) => {
      const arr = byLeg[Number(tr.dataset.mark)] || [];
      const marker = arr[Number(tr.dataset.markOrd)];
      const cell = tr.querySelector(".fpl-dis");
      if (marker && cell) cell.textContent = marker.disFromPrevNm.toFixed(1);
    });
    if (act >= 1 && liveRemain != null) {
      const tr = body.querySelector('tr[data-wp="' + act + '"]');
      const disCell = tr && tr.querySelector(".fpl-dis");
      if (disCell) disCell.textContent = liveRemain.toFixed(1);
    }
  }

  /* ------------------------------------------------------------- nearest */
  function nearest() {
    if (!_status || _status.latitude == null) {
      showPanel("Nearest", "<div class='fpl-pmsg'>No GPS fix.</div>");
      return;
    }
    const here = { lat: _status.latitude, lon: _status.longitude };
    const groups = { airport: [], navaid: [], vfr: [] };
    for (const rec of _db) {
      const group =
        rec.kind === "airport"
          ? "airport"
          : rec.kind === "navaid" || rec.kind === "ifr"
            ? "navaid"
            : rec.kind === "vfr"
              ? "vfr"
              : null;
      if (!group) continue;
      groups[group].push({ rec, dist: distNm(here, rec), brg: bearing(here, rec) });
    }
    const col = (title, arr) => {
      arr.sort((a, b) => a.dist - b.dist);
      const rows = arr
        .slice(0, 6)
        .map(
          ({ rec, dist, brg }) =>
            `<li><button class="fpl-near" data-ident="${esc(rec.ident)}">${esc(rec.ident)}</button>` +
            `<span class="fpl-near-rb">${dist.toFixed(1)} nm · ${String(Math.round(brg)).padStart(3, "0")}°</span></li>`,
        )
        .join("");
      return `<div class="fpl-near-col"><div class="fpl-near-h">${title}</div><ul>${rows || "<li>—</li>"}</ul></div>`;
    };
    showPanel(
      "Nearest",
      `<div class="fpl-near-wrap">${col("Airports", groups.airport)}${col("Navaids", groups.navaid)}${col("Waypoints", groups.vfr)}</div>`,
    );
    el("fpl-panel")
      .querySelectorAll(".fpl-near")
      .forEach((btn) => {
        btn.addEventListener("click", () => {
          const rec = _db.find((x) => x.ident === btn.dataset.ident);
          if (rec) {
            addPoint(rec);
            hidePanel();
          }
        });
      });
  }

  /* ------------------------------------------------------ library (persist) */
  function save() {
    const name = window.prompt("Save flight plan as:");
    if (!name) return;
    fetch("api/flightplans/" + encodeURIComponent(name), {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ points: _edit.map((point) => ({ ...point })) }),
    }).then((res) => {
      if (!res.ok) window.alert("Save failed: " + res.status);
      else openLibrary();
    });
  }

  // The single persistence surface (req 5): one LIBRARY panel that saves the current
  // plan, loads bundled routes + saved plans, and imports/exports .json files — so
  // there is no separate save/load vs import/export split in the toolbar.
  async function openLibrary() {
    const [rRoutes, rPlans] = await Promise.all([
      fetch("api/routes")
        .then((res) => (res.ok ? res.json() : { routes: [] }))
        .catch(() => ({ routes: [] })),
      fetch("api/flightplans")
        .then((res) => (res.ok ? res.json() : { plans: [] }))
        .catch(() => ({ plans: [] })),
    ]);
    const bundled = (rRoutes.routes || []).filter((route) => (route.type || "route") === "route");
    const saved = (rPlans.plans || []).filter((plan) => (plan.type || "route") === "route");
    // Header actions on the current editor plan.
    let html =
      `<div class="fpl-lib-actions">` +
      `<button class="fpl-mini" data-lib="save">Save current…</button>` +
      `<button class="fpl-mini" data-lib="import">Import file…</button>` +
      `<button class="fpl-mini" data-lib="export">Export current</button></div>`;
    if (bundled.length) {
      html +=
        `<div class="fpl-pgroup">Database · illustrative, not AIP</div><ul class="fpl-load-list">` +
        bundled
          .map(
            (route) =>
              `<li><span class="fpl-load-name">${esc(route.name)}</span>` +
              `<span class="fpl-load-sub">${esc(route.airport || "")}${route.runway ? " · RW" + esc(route.runway) : ""} · ${route.count} pts</span>` +
              `<button class="fpl-mini" data-bundled="${esc(route.id)}">LOAD</button></li>`,
          )
          .join("") +
        `</ul>`;
    }
    if (saved.length) {
      html +=
        `<div class="fpl-pgroup">Saved</div><ul class="fpl-load-list">` +
        saved
          .map(
            (plan) =>
              `<li><span class="fpl-load-name">${esc(plan.name)}</span>` +
              `<span class="fpl-load-sub">${plan.legs} legs · ${plan.distanceNm} nm</span>` +
              `<button class="fpl-mini" data-saved-act="act" data-name="${esc(plan.name)}">LOAD</button>` +
              `<button class="fpl-mini" data-saved-act="exp" data-name="${esc(plan.name)}">EXPORT</button>` +
              `<button class="fpl-mini danger" data-saved-act="del" data-name="${esc(plan.name)}" title="Delete" aria-label="Delete ${esc(plan.name)}">${Icons.html("close")}</button></li>`,
          )
          .join("") +
        `</ul>`;
    }
    if (!bundled.length && !saved.length) html += `<div class='fpl-pmsg'>No saved routes</div>`;
    showPanel("Library", html);
    const panel = el("fpl-panel");
    panel.querySelectorAll("[data-lib]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const action = btn.dataset.lib;
        if (action === "save") save();
        else if (action === "import") importRoute();
        else if (action === "export") exportCurrent();
      }),
    );
    panel
      .querySelectorAll("[data-bundled]")
      .forEach((btn) => btn.addEventListener("click", () => loadBundledRoute(btn.dataset.bundled)));
    panel.querySelectorAll("[data-saved-act]").forEach((btn) => {
      const name = btn.dataset.name,
        act = btn.dataset.savedAct;
      btn.addEventListener("click", async () => {
        if (act === "act") {
          await activateSaved(name);
          hidePanel();
        } else if (act === "exp") exportSaved(name);
        else if (act === "del") {
          await fetch("api/flightplans/" + encodeURIComponent(name), { method: "DELETE" });
          openLibrary();
        }
      });
    });
  }

  // Activate a bundled route by id (approach → ILS mode) and mirror it into the editor.
  async function loadBundledRoute(id) {
    const res = await fetch("api/flightplan/load-route", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id }),
    });
    if (!res.ok) {
      const e = await res.json().catch(() => ({}));
      window.alert("Load failed: " + (e.detail || res.status));
      return;
    }
    _edit = (await res.json()).points.map(toEdit);
    _mod = false;
    render();
    hidePanel();
  }
  async function activateSaved(name) {
    const res = await fetch(`api/flightplans/${encodeURIComponent(name)}/activate`, {
      method: "POST",
    });
    if (res.ok) {
      _edit = (await res.json()).points.map(toEdit);
      _mod = false;
      render();
    }
  }

  /* ----------------------------------------------------- import / export */
  function importRoute() {
    const inp = el("fpl-import-file");
    if (inp) inp.click();
  }
  async function onImportFile(ev) {
    const file = ev.target.files && ev.target.files[0];
    ev.target.value = ""; // allow re-importing the same file later
    if (!file) return;
    let doc;
    try {
      doc = JSON.parse(await file.text());
    } catch {
      window.alert("Import failed: not valid JSON.");
      return;
    }
    const name =
      doc && typeof doc.name === "string" && doc.name.trim()
        ? doc.name
        : (file.name || "imported").replace(/\.json$/i, "");
    const safe = name.replace(/[^A-Za-z0-9 _-]/g, "_").slice(0, 64) || "imported";
    const res = await fetch(`api/flightplans/${encodeURIComponent(safe)}/import`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(doc),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      window.alert("Import failed: " + (err.detail || res.status));
      return;
    }
    // Adopt the imported route into the editor so it shows immediately (it is also
    // saved in the library now under `safe`).
    const saved = await fetch("api/flightplans/" + encodeURIComponent(safe));
    if (saved.ok) {
      _edit = (await saved.json()).points.map(toEdit);
      _mod = true;
      render();
    }
    window.alert(`Imported "${safe}" into the library.`);
  }
  // Export the current editor route as a route document (.json) download.
  function exportCurrent() {
    if (_edit.length < 2) {
      window.alert("Add at least two waypoints to export.");
      return;
    }
    const doc = {
      schemaVersion: 1,
      name: "route",
      type: "route",
      points: _edit.map((point) => {
        const rec = { ident: point.ident, lat: point.lat, lon: point.lon };
        if (point.targetAltFt != null) rec.altFt = point.targetAltFt;
        if (point.altType && point.altType !== "at") rec.altType = point.altType;
        if (point.vnavRate != null) rec.vnavRate = point.vnavRate;
        return rec;
      }),
    };
    download("route.json", JSON.stringify(doc, null, 2));
  }
  // Export a named saved plan via the server (canonical route-document shape).
  async function exportSaved(name) {
    const res = await fetch(`api/flightplans/${encodeURIComponent(name)}/export`);
    if (!res.ok) {
      window.alert("Export failed: " + res.status);
      return;
    }
    download(`${name}.json`, JSON.stringify(await res.json(), null, 2));
  }
  /* ----------------------------------------------------------- panel/util */
  // The shared pop-over. A titled header with a ✕ makes it dismissible (req 6); it is
  // also closed by Escape, an outside click, or re-pressing its function key.
  function showPanel(title, html) {
    const panel = el("fpl-panel");
    if (!panel) return;
    panel.innerHTML =
      `<div class="fpl-panel-head"><span class="fpl-panel-title">${esc(title)}</span>` +
      `<button class="fpl-panel-x" type="button" aria-label="Close">${Icons.html("close")}</button></div>` +
      `<div class="fpl-panel-body">${html}</div>`;
    panel.hidden = false;
    panel.querySelector(".fpl-panel-x").addEventListener("click", hidePanel);
  }
  function hidePanel() {
    const panel = el("fpl-panel");
    if (panel) panel.hidden = true;
    _panelKey = null;
  }
  const panelOpen = () => {
    const panel = el("fpl-panel");
    return panel && !panel.hidden;
  };
  const el = (id) => document.getElementById(id);
  // `esc()` (HTML escaping) is a shared global from util.js.

  /* ----------------------------------------------------------------- wire */
  function wireSearch() {
    const inp = el("fpl-search"),
      results = el("fpl-results");
    if (!inp) return;
    inp.addEventListener("input", () => {
      const hits = search(inp.value);
      results.innerHTML = hits
        .map(
          (hit) =>
            `<li data-ident="${esc(hit.ident)}"><span class="fpl-glyph">${glyph(hit.kind)}</span>${esc(hit.ident)}` +
            `<span class="fpl-res-sub">${esc(hit.type || hit.kind || "")}${hit.country ? " · " + esc(hit.country) : ""}</span></li>`,
        )
        .join("");
      results.hidden = !hits.length;
    });
    results.addEventListener("click", (e) => {
      const li = e.target.closest("li[data-ident]");
      if (!li) return;
      const rec = _db.find((x) => x.ident === li.dataset.ident);
      if (!rec) return;
      if (_dirMode) {
        directTo(rec.ident);
        _dirMode = false;
      } else addPoint(rec);
      inp.value = "";
      results.hidden = true;
      results.innerHTML = "";
    });
  }

  function wireKeys() {
    document.querySelectorAll("#pane-fpl [data-fpl]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const k = btn.dataset.fpl;
        // Re-pressing the key that owns the open panel closes it (toggle, req 6).
        if (panelOpen() && _panelKey === k) {
          hidePanel();
          return;
        }
        hidePanel();
        if (k === "dirto") {
          _dirMode = true;
          el("fpl-search").focus();
        } else if (k === "nrst") {
          _panelKey = k;
          nearest();
        } else if (k === "library") {
          _panelKey = k;
          openLibrary();
        } else if (k === "clear") clearActive();
      });
    });
    const file = el("fpl-import-file");
    if (file) file.addEventListener("change", onImportFile);
    const exec = el("fpl-exec");
    if (exec) exec.addEventListener("click", putActive);
    // Global dismiss: Escape, or a click outside the panel and its opening buttons.
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && panelOpen()) hidePanel();
    });
    document.addEventListener("click", (e) => {
      if (!panelOpen()) return;
      const panel = el("fpl-panel");
      if (panel.contains(e.target)) return;
      if (e.target.closest && e.target.closest('[data-fpl], [data-act="appr"]')) return;
      hidePanel();
    });
  }

  /* ------------------------------------------------------------- lifecycle */
  function init() {
    wireSearch();
    wireKeys();
    loadDb().then(() => render());
    // Seed the editor from any already-active plan.
    fetch("api/flightplan")
      .then((res) => (res.ok ? res.json() : null))
      .then((plan) => {
        if (plan && plan.points && plan.points.length) {
          _edit = plan.points.map(toEdit);
          _mod = false;
          render();
        }
      })
      .catch(() => {});
  }
  function onShow() {
    render();
  }
  function onHide() {
    hidePanel();
  }
  function onTelemetry(t) {
    _nav = t.nav || null;
    _status = t.status || null;
    // Keep the editor mirrored to the active plan when we have no local edits — but
    // NOT while NAV/OBS is engaged: OBS replaces the backend plan with a single
    // station, and mirroring that would wipe the route the pilot built. The route
    // stays visible here until they leave NAV (which resumes it) or edit + activate.
    if (!_mod && _nav && _nav.mode !== "obs" && _nav.route && _nav.route.length) {
      const same =
        _nav.route.length === _edit.length &&
        _nav.route.every((point, i) => _edit[i] && _edit[i].ident === point.ident);
      if (!same) _edit = _nav.route.map(toEdit);
    }
    render();
  }

  return { init, onShow, onHide, onTelemetry };
})();
