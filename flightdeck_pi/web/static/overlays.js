/*
 * overlays.js — client-side GeoTIFF overlay charts for the Map tab
 * ================================================================
 * Add a georeferenced GeoTIFF that draws ON TOP of the basemap (toggleable,
 * with opacity). The browser decodes the .tif with georaster — no GDAL on the
 * device. The raw file is stored server-side (PUT /api/overlays/{id}) so the
 * overlay survives a restart; on load we fetch each file back and re-decode.
 *
 *     Overlays.init(map)   // build the manager + restore saved overlays
 *
 * Caveat: decoding happens in the browser, so very large charts (hundreds of
 * MB) are slow/heavy on a tablet — those are better pre-tiled as basemaps.
 */

const Overlays = (() => {
  const ctx = { map: null };
  const items = []; // { id, name, layer, opacity, visible }
  let seq = 1;

  function init(map) {
    ctx.map = map;
    on("tiff-file", "change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) addTiff(file);
      e.target.value = "";
    });
    load();
  }

  function ready() {
    return typeof parseGeoraster !== "undefined" && typeof GeoRasterLayer !== "undefined";
  }

  async function decode(buffer, opacity) {
    const georaster = await parseGeoraster(buffer);
    return new GeoRasterLayer({ georaster, opacity, resolution: 256 });
  }

  /** Add a decoded layer to the map (above the basemap) and the list. */
  function addLayer(id, name, layer, opacity) {
    layer.addTo(ctx.map);
    if (layer.bringToFront) layer.bringToFront(); // above the basemap, below track/ownship
    items.push({ id, name, layer, opacity, visible: true });
    render();
  }

  async function addTiff(file) {
    if (!ready()) {
      window.alert("GeoTIFF support failed to load.");
      return;
    }
    let layer;
    try {
      layer = await decode(await file.arrayBuffer(), 0.85);
    } catch (err) {
      window.alert(
        "Could not read that GeoTIFF. It must be a georeferenced TIFF.\n\n" +
          (err && err.message ? err.message : ""),
      );
      return;
    }
    // Persist the raw file server-side so the overlay survives a restart.
    const stem = file.name.replace(/\.[^.]+$/, "") || `overlay${seq++}`;
    let id = stem;
    try {
      const res = await fetch(`api/overlays/${encodeURIComponent(stem)}`, {
        method: "PUT",
        body: file,
      });
      if (res.ok) id = (await res.json()).id;
    } catch {
      /* offline — the overlay shows this session but won't persist */
    }
    addLayer(id, file.name, layer, 0.85);
    const bounds = layer.getBounds && layer.getBounds();
    if (bounds && bounds.isValid()) ctx.map.fitBounds(bounds);
  }

  /** Restore overlays saved on the server (decoded client-side). */
  async function load() {
    if (!ready()) return;
    try {
      const res = await fetch("api/overlays");
      if (!res.ok) return;
      const { overlays } = await res.json();
      for (const overlay of overlays || []) {
        try {
          const response = await fetch(`api/overlays/${encodeURIComponent(overlay.id)}`);
          if (!response.ok) continue;
          const layer = await decode(await response.arrayBuffer(), 0.85);
          addLayer(overlay.id, overlay.name || overlay.id, layer, 0.85);
        } catch {
          /* skip a bad overlay rather than break the rest */
        }
      }
    } catch {
      /* offline / none saved */
    }
  }

  function byOverlayId(id) {
    return items.find((overlay) => overlay.id === id);
  }

  function toggle(id) {
    const overlay = byOverlayId(id);
    if (!overlay) return;
    overlay.visible = !overlay.visible;
    if (overlay.visible) {
      overlay.layer.addTo(ctx.map);
      if (overlay.layer.bringToFront) overlay.layer.bringToFront();
    } else {
      ctx.map.removeLayer(overlay.layer);
    }
    render();
  }
  function setOpacity(id, pct) {
    const overlay = byOverlayId(id);
    if (!overlay) return;
    overlay.opacity = pct / 100;
    if (overlay.layer.setOpacity) overlay.layer.setOpacity(overlay.opacity);
  }
  function zoom(id) {
    const overlay = byOverlayId(id);
    const bounds = overlay && overlay.layer.getBounds && overlay.layer.getBounds();
    if (bounds && bounds.isValid()) ctx.map.fitBounds(bounds);
  }
  function remove(id) {
    const i = items.findIndex((overlay) => overlay.id === id);
    if (i < 0) return;
    ctx.map.removeLayer(items[i].layer);
    fetch(`api/overlays/${encodeURIComponent(id)}`, { method: "DELETE" }).catch(() => {});
    items.splice(i, 1);
    render();
  }

  function render() {
    const list = byId("overlay-list");
    if (!list) return;
    list.innerHTML = "";
    if (!items.length) {
      list.appendChild(el("li", "lp-empty", "No overlays"));
      return;
    }
    for (const overlay of items) {
      const row = el("li", "lp-row");

      const eye = el("button", "lp-icon-btn lp-eye " + (overlay.visible ? "is-on" : "is-off"));
      eye.appendChild(Icons.el(overlay.visible ? "eye" : "eyeOff"));
      eye.type = "button";
      eye.title = overlay.visible ? "Hide" : "Show";
      eye.setAttribute("aria-label", eye.title);
      eye.addEventListener("click", () => toggle(overlay.id));
      row.appendChild(eye);

      const name = el("span", "lp-name");
      name.title = "Zoom to overlay";
      name.addEventListener("click", () => zoom(overlay.id));
      name.appendChild(el("span", null, overlay.name));
      row.appendChild(name);

      const op = el("input", "lp-opacity");
      op.type = "range";
      op.min = "10";
      op.max = "100";
      op.value = String(Math.round(overlay.opacity * 100));
      op.title = "Opacity";
      op.addEventListener("input", (e) => setOpacity(overlay.id, Number(e.target.value)));
      row.appendChild(op);

      const del = el("button", "lp-icon-btn");
      del.appendChild(Icons.el("trash"));
      del.type = "button";
      del.title = "Remove";
      del.setAttribute("aria-label", "Remove");
      del.addEventListener("click", () => remove(overlay.id));
      row.appendChild(del);

      list.appendChild(row);
    }
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }
  function byId(id) {
    return document.getElementById(id);
  }
  function on(id, event, handler) {
    const node = byId(id);
    if (node) node.addEventListener(event, handler);
  }

  return { init };
})();
