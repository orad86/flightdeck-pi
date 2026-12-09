/*
 * layers.js — Basemap + Layers managers for the Map tab
 * ======================================================
 * Two flyout managers, opened from the Map toolbar:
 *
 *   • Basemap  the single active base layer to work over — Street (OSM), a
 *              sample chart, or a user-loaded GeoTIFF (decoded in-browser via
 *              georaster in the mock; the Pi serves pre-tiled charts instead).
 *
 *   • Layers   every map OBJECT in one list: user waypoints plus each object
 *              from an imported GPX (waypoints, routes, tracks), one row each
 *              with on/off · edit · remove. Importing a GPX adds its objects
 *              here (its waypoints become editable waypoints); waypoints can be
 *              added, cleared, and exported to GPX / KML / CSV.
 *
 * Initialised with the shared Leaflet map:
 *     Layers.init(map, { getOwnshipLatLng })
 *
 * Waypoint objects persist in localStorage; routes/tracks reload by re-import.
 */

const Layers = (() => {
  const ACCENT = "#ff5a1f";
  const ROUTE_COLOR = "#e0a200";
  const TRACK_COLOR = "#d6392a";

  const ctx = {
    map: null,
    getOwnshipLatLng: () => null,
    placing: false, // when armed, the next map click drops a waypoint
    editingId: null, // object currently being edited inline
    lastServerSig: "", // last-seen server object-set signature (background sync)
  };

  let nextId = 1;
  let wpSeq = 1;
  const uid = (prefix) => `${prefix}-${nextId++}`;

  const basemaps = []; // { id, name, layer, bounds, removable }
  const objects = []; // see createWaypoint / createLine for shape
  const { collectPoints, gpxLatLng, firstTagText } = window.ExportFormats; // GPX import

  /* ============================================================= */
  /* Setup                                                         */
  /* ============================================================= */

  function init(map, options) {
    ctx.map = map;
    ctx.getOwnshipLatLng = (options && options.getOwnshipLatLng) || (() => null);

    on("gpx-file", "change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) Obj.importGpx(file);
      e.target.value = "";
    });
    on("wp-add-map", "click", Obj.armPlacement);
    on("wp-clear", "click", Obj.clearAll);
    on("wp-export-open", "click", () => {
      if (window.openExportMenu)
        window.openExportMenu("Export waypoints", (fmt) => Obj.exportWaypoints(fmt));
    });

    ctx.map.on("click", (e) => {
      if (ctx.placing) Obj.placeWaypoint(e.latlng.lat, e.latlng.lng);
    });

    Basemaps.addDefaults();
    Basemaps.loadCharts(); // append any pre-tiled GeoTIFF charts from /api/charts
    Obj.load(); // all map objects (waypoints + GPX routes/tracks) from the server
    // Adopt server-side changes made elsewhere (e.g. another browser or API client adding a waypoint)
    // without a manual reload; guarded so it never disrupts an in-progress edit.
    pollWhileVisible(Obj.syncFromServer, 4000);
    Basemaps.render();
    Obj.render();
  }

  /* ============================================================= */
  /* Basemap manager (single active base layer)                    */
  /* ============================================================= */

  const Basemaps = {
    addDefaults() {
      // The offline basemap served by the Pi (ADR-0003). The tiles are fetched
      // per device by scripts/fetch-tiles.sh, not shipped (ADR-0037); without
      // them the map shows a blank background. Charts come from /api/charts.
      basemaps.push({
        id: uid("base"),
        name: "Local map",
        layer: L.tileLayer("tiles/{z}/{x}/{y}.png", {
          maxNativeZoom: 8, // highest zoom the setup fetch covers (docs/20-deployment.md §5)
          maxZoom: 16, // allow zooming past it (upscaled) so the fix stays reachable
          noWrap: true,
          attribution: "© OpenStreetMap · © CARTO",
        }),
        bounds: null,
        removable: false,
      });
      Basemaps.select(basemaps[0].id);
    },

    /** Append pre-tiled georeferenced charts served by the Pi (offline). */
    async loadCharts() {
      try {
        const res = await fetch("api/charts");
        if (!res.ok) return;
        const data = await res.json();
        let added = 0;
        for (const chart of data.charts || []) {
          if (!chart.url) continue;
          const bounds = chart.bounds ? L.latLngBounds(chart.bounds) : null;
          const opts = { noWrap: true };
          if (chart.maxZoom != null) {
            opts.maxNativeZoom = chart.maxZoom;
            opts.maxZoom = Math.max(chart.maxZoom, 16); // allow upscaling past native
          }
          if (chart.minZoom != null) opts.minZoom = chart.minZoom;
          if (bounds) opts.bounds = bounds;
          basemaps.push({
            id: "chart-" + chart.id,
            name: chart.name || chart.id,
            layer: L.tileLayer(chart.url, opts),
            bounds,
            removable: true,
            chartId: chart.id, // server-side id, for delete
          });
          added++;
        }
        if (added) Basemaps.render();
      } catch {
        /* offline / no charts endpoint — the local basemap stands alone */
      }
    },

    select(id) {
      const next = basemaps.find((basemap) => basemap.id === id);
      if (!next) return;
      const cur = basemaps.find((basemap) => basemap.id === ctx.activeBasemap);
      if (cur && cur.layer) ctx.map.removeLayer(cur.layer);
      next.layer.addTo(ctx.map);
      if (next.layer.bringToBack) next.layer.bringToBack(); // keep below tracks/markers
      ctx.activeBasemap = id;
      if (next.bounds && next.bounds.isValid && next.bounds.isValid())
        ctx.map.fitBounds(next.bounds);
      Basemaps.render();
    },

    remove(id) {
      const i = basemaps.findIndex((basemap) => basemap.id === id);
      if (i < 0 || !basemaps[i].removable) return;
      const entry = basemaps[i];
      if (!window.confirm(`Remove chart "${entry.name}"?`)) return;
      if (ctx.activeBasemap === id) Basemaps.select(basemaps[0].id);
      else if (entry.layer) ctx.map.removeLayer(entry.layer);
      // Charts are persisted server-side — delete the tiles there too.
      if (entry.chartId) {
        fetch(`api/charts/${encodeURIComponent(entry.chartId)}`, { method: "DELETE" }).catch(
          () => {},
        );
      }
      basemaps.splice(i, 1);
      Basemaps.render();
    },

    render() {
      const list = byId("basemap-list");
      list.innerHTML = "";
      for (const basemap of basemaps) {
        const row = el("li", "lp-row");
        const active = basemap.id === ctx.activeBasemap;
        const radio = el("button", "lp-radio" + (active ? " is-selected" : ""), active ? "◉" : "○");
        radio.type = "button";
        radio.addEventListener("click", () => Basemaps.select(basemap.id));
        row.appendChild(radio);

        const name = el("span", "lp-name", basemap.name);
        name.title = "Zoom to basemap";
        name.addEventListener("click", () => Basemaps.select(basemap.id));
        row.appendChild(name);

        if (basemap.removable)
          row.appendChild(iconBtn("trash", "Remove", () => Basemaps.remove(basemap.id)));
        list.appendChild(row);
      }
    },
  };

  /* ============================================================= */
  /* Layers / objects manager                                      */
  /* ============================================================= */

  const Obj = {
    /* ---- creation ---- */
    createWaypoint(data, opts) {
      const wp = {
        id: data.id || uid("wp"), // keep a server-assigned id stable across reloads
        kind: "waypoint",
        name: data.name,
        symbol: data.symbol || "●",
        color: data.color || ACCENT,
        lat: data.lat,
        lon: data.lon,
        visible: true,
        marker: null,
      };
      objects.push(wp);
      drawWaypoint(wp);
      if (!opts || !opts.batch) {
        Obj.persist();
        Obj.render();
      }
      return wp;
    },
    createLine(kind, name, latlngs, color, opts) {
      const obj = {
        id: uid(kind),
        kind,
        name,
        color,
        latlngs,
        visible: true,
        line: L.polyline(latlngs, { color, weight: 3 }),
      };
      obj.line.addTo(ctx.map);
      objects.push(obj);
      if (!opts || !opts.batch) {
        Obj.persist();
        Obj.render();
      }
      return obj;
    },

    /* ---- waypoint placement ---- */
    armPlacement() {
      ctx.placing = true;
      byId("navmap").classList.add("adding-wp");
    },
    disarm() {
      ctx.placing = false;
      byId("navmap").classList.remove("adding-wp");
    },
    placeWaypoint(lat, lon) {
      Obj.disarm();
      const wp = Obj.createWaypoint({ name: `WP${wpSeq++}`, lat, lon, symbol: "●", color: ACCENT });
      Obj.beginEdit(wp.id); // open the new waypoint for naming straight away
      openLayersFlyout(); // a map click closed the flyout — bring it back with the editor
    },
    /* ---- GPX import: explode into individual editable objects ---- */
    importGpx(file) {
      const reader = new FileReader();
      reader.onload = () => {
        const text = String(reader.result);
        const doc = new DOMParser().parseFromString(text, "application/xml");
        // getElementsByTagName (not querySelector) so GPX's default XML namespace
        // doesn't make selectors silently match nothing — notably in Safari.
        if (doc.getElementsByTagName("parsererror").length) {
          window.alert("Could not read that GPX file.");
          return;
        }
        const all = [];
        const each = (nodes, fn) => Array.prototype.forEach.call(nodes, fn);
        let added = 0;

        each(doc.getElementsByTagName("wpt"), (wpt) => {
          const ll = gpxLatLng(wpt);
          if (!ll) return;
          all.push(ll);
          added++;
          Obj.createWaypoint(
            { name: firstTagText(wpt, "name") || `WP${wpSeq++}`, lat: ll[0], lon: ll[1] },
            { batch: true },
          );
        });
        each(doc.getElementsByTagName("rte"), (rte, i) => {
          const pts = collectPoints(rte, "rtept", all);
          if (pts.length > 1) {
            added++;
            Obj.createLine(
              "route",
              firstTagText(rte, "name") || `Route ${i + 1}`,
              pts,
              ROUTE_COLOR,
              {
                batch: true,
              },
            );
          }
        });
        each(doc.getElementsByTagName("trkseg"), (seg, i) => {
          const pts = collectPoints(seg, "trkpt", all);
          if (pts.length > 1) {
            added++;
            Obj.createLine("track", `Track ${i + 1}`, pts, TRACK_COLOR, { batch: true });
          }
        });

        if (!added) {
          window.alert("No waypoints, routes, or tracks found in that GPX.");
          return;
        }
        Obj.persist(); // all exploded objects persist server-side
        Obj.render();
        if (all.length) ctx.map.fitBounds(L.latLngBounds(all));
      };
      reader.onerror = () => window.alert("Could not read that GPX file.");
      reader.readAsText(file);
    },

    /* ---- per-object actions ---- */
    toggle(id) {
      const obj = byObjId(id);
      if (!obj) return;
      obj.visible = !obj.visible;
      const layer = obj.marker || obj.line;
      if (obj.visible) layer.addTo(ctx.map);
      else ctx.map.removeLayer(layer);
      Obj.render();
    },
    remove(id) {
      const obj = byObjId(id);
      if (!obj) return;
      const layer = obj.marker || obj.line;
      if (layer) ctx.map.removeLayer(layer);
      objects.splice(objects.indexOf(obj), 1);
      Obj.persist();
      Obj.render();
    },
    zoom(id) {
      const obj = byObjId(id);
      if (!obj) return;
      if (obj.kind === "waypoint")
        ctx.map.setView([obj.lat, obj.lon], Math.max(ctx.map.getZoom(), 14));
      else if (obj.latlngs) ctx.map.fitBounds(L.latLngBounds(obj.latlngs));
    },
    // Remove ALL map objects — user waypoints and everything loaded from GPX.
    clearAll() {
      if (!objects.length) return;
      if (!window.confirm("Remove all waypoints and GPX objects?")) return;
      for (const obj of objects) {
        const layer = obj.marker || obj.line;
        if (layer) ctx.map.removeLayer(layer);
      }
      objects.length = 0;
      Obj.persist();
      Obj.render();
    },

    beginEdit(id) {
      ctx.editingId = id;
      Obj.render();
    },
    cancelEdit() {
      ctx.editingId = null;
      Obj.render();
    },

    /* ---- export waypoints ---- */
    exportWaypoints(fmt) {
      const wpts = objects.filter((obj) => obj.kind === "waypoint");
      if (!wpts.length) {
        window.alert("No waypoints to export.");
        return;
      }
      const { waypoints, MIME } = window.ExportFormats;
      download(`waypoints.${fmt}`, waypoints[fmt](wpts), MIME[fmt]);
    },

    /* ---- persistence: the whole object set, server-side (survives restart) ---- */
    // Build in-memory objects from a server list (waypoints + GPX lines).
    _apply(saved) {
      for (const obj of saved || []) {
        if (obj.kind === "waypoint") {
          Obj.createWaypoint(
            {
              id: obj.id,
              name: obj.name,
              lat: obj.lat,
              lon: obj.lon,
              symbol: obj.symbol,
              color: obj.color,
            },
            { batch: true },
          );
        } else if (Array.isArray(obj.latlngs)) {
          Obj.createLine(obj.kind, obj.name, obj.latlngs, obj.color, { batch: true });
        }
      }
    },
    async load() {
      try {
        const res = await fetch("api/objects");
        if (!res.ok) return;
        const { objects: saved } = await res.json();
        ctx.lastServerSig = JSON.stringify(saved || []);
        Obj._apply(saved);
        if (saved && saved.length) Obj.render();
      } catch {
        /* offline / nothing saved — start empty */
      }
    },
    // Replace all objects with a fresh server list (used by the background sync so a
    // an API-added waypoint appears without a manual reload). Clears markers first.
    reload(saved) {
      for (const obj of objects) {
        const layer = obj.marker || obj.line;
        if (layer) ctx.map.removeLayer(layer);
      }
      objects.length = 0;
      Obj._apply(saved);
      Obj.render();
    },
    // Poll the server; if the set changed underneath us (e.g. an API client dropped a
    // waypoint) and we are not mid-edit/placement, adopt it. Signature-compared so our
    // own writes don't trigger a rebuild.
    async syncFromServer() {
      if (ctx.placing || ctx.editingId) return; // never yank the map out from under an edit
      try {
        const res = await fetch("api/objects");
        if (!res.ok) return;
        const { objects: saved } = await res.json();
        const json = JSON.stringify(saved || []);
        if (json === ctx.lastServerSig) return;
        ctx.lastServerSig = json;
        Obj.reload(saved || []);
      } catch {
        /* offline — try again next tick */
      }
    },
    persist() {
      const data = objects.map((obj) =>
        obj.kind === "waypoint"
          ? {
              kind: "waypoint",
              id: obj.id,
              name: obj.name,
              symbol: obj.symbol,
              color: obj.color,
              lat: obj.lat,
              lon: obj.lon,
            }
          : { kind: obj.kind, name: obj.name, color: obj.color, latlngs: obj.latlngs },
      );
      // Record what we sent so the background sync recognises our own write and skips it.
      ctx.lastServerSig = JSON.stringify(data);
      fetch("api/objects", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ objects: data }),
      }).catch(() => {
        /* offline — the next change retries; UI state is unaffected */
      });
    },

    /* ---- rendering ---- */
    render() {
      const list = byId("obj-list");
      list.innerHTML = "";
      if (!objects.length) {
        list.appendChild(el("li", "lp-empty", "No waypoints"));
        return;
      }
      for (const obj of objects) {
        list.appendChild(obj.id === ctx.editingId ? editorRow(obj) : objectRow(obj));
      }
    },
  };

  /* normal list row: on/off · badge+name · edit · remove */
  function objectRow(obj) {
    const row = el("li", "lp-row");
    row.appendChild(eyeBtn(obj.visible, () => Obj.toggle(obj.id)));

    const badge = el("span", "obj-badge obj-" + obj.kind, KIND_LABEL[obj.kind]);
    if (obj.kind === "waypoint") badge.style.color = obj.color;
    row.appendChild(badge);

    const name = el("span", "lp-name");
    name.title = "Edit";
    name.addEventListener("click", () => Obj.beginEdit(obj.id)); // press the item to edit
    name.appendChild(el("span", null, obj.name));
    name.appendChild(
      el(
        "small",
        "lp-meta",
        obj.kind === "waypoint"
          ? `${obj.lat.toFixed(5)}, ${obj.lon.toFixed(5)}`
          : `${obj.latlngs.length} pts`,
      ),
    );
    row.appendChild(name);

    row.appendChild(iconBtn("trash", "Remove", () => Obj.remove(obj.id)));
    return row;
  }

  /* inline editor row (kind-specific). */
  function editorRow(obj) {
    const row = el("li", "lp-row lp-edit");
    const nameI = mkInput("text", obj.name);
    nameI.placeholder = "Name";

    let symbolSel, colorI, latI, lonI;
    row.appendChild(field("Name", nameI));

    if (obj.kind === "waypoint") {
      symbolSel = mkSelect(["●", "▲", "■", "★", "✚", "⚑"], obj.symbol);
      colorI = mkInput("color", obj.color);
      latI = mkInput("number", String(obj.lat));
      lonI = mkInput("number", String(obj.lon));
      const r1 = el("div", "lp-edit-row");
      r1.append(field("Symbol", symbolSel), field("Colour", colorI));
      const r2 = el("div", "lp-edit-row");
      r2.append(field("Lat", latI), field("Lon", lonI));
      row.append(r1, r2);
    } else {
      colorI = mkInput("color", obj.color);
      row.appendChild(field("Colour", colorI));
    }

    const actions = el("div", "lp-edit-row");
    const save = el("button", "btn btn-sm btn-primary", "Save");
    save.type = "button";
    save.addEventListener("click", () => {
      obj.name = (nameI.value || "").trim() || obj.name;
      obj.color = colorI.value;
      if (obj.kind === "waypoint") {
        obj.symbol = symbolSel.value;
        const la = parseFloat(latI.value);
        const lo = parseFloat(lonI.value);
        if (isLat(la) && isLon(lo)) {
          obj.lat = la;
          obj.lon = lo;
        }
        if (obj.marker) ctx.map.removeLayer(obj.marker);
        if (obj.visible) drawWaypoint(obj);
      } else if (obj.line) {
        obj.line.setStyle({ color: obj.color });
      }
      ctx.editingId = null;
      Obj.persist();
      Obj.render();
    });
    const cancel = el("button", "btn btn-sm", "Cancel");
    cancel.type = "button";
    cancel.addEventListener("click", Obj.cancelEdit);
    actions.append(save, cancel);
    row.appendChild(actions);
    return row;
  }

  const KIND_LABEL = { waypoint: "WPT", route: "RTE", track: "TRK" };

  /* ============================================================= */
  /* Markers                                                       */
  /* ============================================================= */

  // Only "#rrggbb" may reach a style attribute (the server enforces the same, ADR-0036).
  const safeColor = (color) => (/^#[0-9a-f]{6}$/i.test(String(color)) ? color : "#ff5a1f");

  function drawWaypoint(wp) {
    const icon = L.divIcon({
      className: "waypoint",
      html:
        `<div class="mk-upright"><span class="wp-symbol" style="color:${safeColor(wp.color)}">${esc(wp.symbol)}</span>` +
        `<span class="wp-label">${esc(wp.name)}</span></div>`,
      iconSize: [24, 24],
      iconAnchor: [12, 12],
    });
    wp.marker = L.marker([wp.lat, wp.lon], { icon }).addTo(ctx.map);
    wp.marker.on("click", () => Obj.zoom(wp.id));
  }

  /* ============================================================= */
  /* DOM + small helpers                                           */
  /* ============================================================= */

  function eyeBtn(visible, handler) {
    const btn = iconBtn(visible ? "eye" : "eyeOff", visible ? "Hide" : "Show", handler);
    btn.classList.add("lp-eye", visible ? "is-on" : "is-off");
    return btn;
  }
  function iconBtn(icon, title, handler) {
    const btn = el("button", "lp-icon-btn");
    btn.appendChild(Icons.el(icon));
    btn.type = "button";
    btn.title = title;
    btn.setAttribute("aria-label", title);
    btn.addEventListener("click", handler);
    return btn;
  }
  function field(label, input) {
    const wrap = el("label", "ff");
    wrap.appendChild(el("span", null, label));
    wrap.appendChild(input);
    return wrap;
  }
  function mkInput(type, value) {
    const i = document.createElement("input");
    i.type = type;
    if (type === "number") i.step = "any";
    i.className = type === "color" ? "mc-color" : "lp-input";
    i.value = value;
    return i;
  }
  function mkSelect(opts, value) {
    const select = document.createElement("select");
    select.className = "select select-sm";
    for (const choice of opts) {
      const opt = document.createElement("option");
      opt.value = choice;
      opt.textContent = choice;
      select.appendChild(opt);
    }
    select.value = value;
    return select;
  }
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }
  function isLat(value) {
    return Number.isFinite(value) && value >= -90 && value <= 90;
  }
  function isLon(value) {
    return Number.isFinite(value) && value >= -180 && value <= 180;
  }
  /** Open (or re-open) the Layers flyout — used after dropping a waypoint. */
  function openLayersFlyout() {
    document
      .querySelectorAll(".flyout.is-open")
      .forEach((flyout) => flyout.classList.remove("is-open"));
    document.querySelectorAll(".tool.is-active").forEach((t) => t.classList.remove("is-active"));
    const fly = byId("fam-layers");
    if (fly) fly.classList.add("is-open");
    const tool = document.querySelector('.tool[data-fam="layers"]');
    if (tool) tool.classList.add("is-active");
  }

  function byId(id) {
    return document.getElementById(id);
  }
  function byObjId(id) {
    return objects.find((obj) => obj.id === id);
  }
  function on(id, event, handler) {
    const node = byId(id);
    if (node) node.addEventListener(event, handler);
  }

  return { init };
})();
