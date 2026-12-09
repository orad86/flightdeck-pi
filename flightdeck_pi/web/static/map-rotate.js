/*
 * map-rotate.js — track-up rotation for a Leaflet map, without a plugin
 * =====================================================================
 * Track-up turns the whole map so the course points to the top of the
 * screen. Leaflet has no rotation of its own, so (ADR-0037) we do it with CSS:
 *
 *   1. The map container is grown to a square the size of the visible area's
 *      diagonal and centred on that area. When it turns, no blank corners
 *      show. Leaflet loads tiles for the bigger box.
 *   2. The container gets `transform: rotate(<bearing>)` about its centre,
 *      which is also the map centre. With follow on, that is the ownship.
 *   3. The Leaflet controls (zoom, attribution) are moved to a host outside
 *      the rotating box, so they stay upright and inside the visible area.
 *   4. Mouse and touch positions are rotated back before Leaflet sees them,
 *      so clicks, wheel zoom and pinch zoom land on the right spot.
 *   5. Panning by drag is turned off while rotated (it would pan sideways).
 *   6. Labels are turned upright through the `--map-bearing` CSS variable
 *      (see the `.is-rotated` rules in css/map.css).
 *
 *     const rot = MapRotate.attach(map);
 *     rot.setBearing(-courseDeg);   // 0 = north-up
 */

const MapRotate = (() => {
  "use strict";

  function attach(map) {
    const el = map.getContainer();
    const wrap = el.parentElement; // the visible box (.map-wrap)

    // Controls live in an upright host the size of the visible area. It has
    // the leaflet-container class so Leaflet's own control styles still apply.
    const ctrlHost = document.createElement("div");
    ctrlHost.className = "leaflet-container map-ctrl-host";
    wrap.insertBefore(ctrlHost, el.nextSibling);
    if (map._controlContainer) ctrlHost.appendChild(map._controlContainer);

    let bearing = 0; // degrees, clockwise on screen; kept unwrapped
    let dragWasOn = map.dragging.enabled();

    // (4) Map a screen point back into the unrotated container frame.
    const plainEventPoint = map.mouseEventToContainerPoint.bind(map);
    map.mouseEventToContainerPoint = function (e) {
      if (!bearing) return plainEventPoint(e);
      const rect = wrap.getBoundingClientRect();
      const dx = e.clientX - (rect.left + rect.width / 2);
      const dy = e.clientY - (rect.top + rect.height / 2);
      const angle = (-bearing * Math.PI) / 180;
      const size = map.getSize();
      return L.point(
        size.x / 2 + dx * Math.cos(angle) - dy * Math.sin(angle),
        size.y / 2 + dx * Math.sin(angle) + dy * Math.cos(angle),
      );
    };

    // (1) Grow the container to the diagonal square, centred on the wrap.
    function layout() {
      if (!bearing) return;
      const width = wrap.clientWidth;
      const height = wrap.clientHeight;
      const diag = Math.ceil(Math.hypot(width, height));
      Object.assign(el.style, {
        inset: "auto",
        width: `${diag}px`,
        height: `${diag}px`,
        left: `${(width - diag) / 2}px`,
        top: `${(height - diag) / 2}px`,
      });
      map.invalidateSize({ pan: true }); // keeps the map centre where it was
    }

    function enterRotated() {
      el.classList.add("is-rotated");
      dragWasOn = map.dragging.enabled();
      map.dragging.disable(); // (5)
      layout();
    }

    function leaveRotated() {
      el.classList.remove("is-rotated");
      for (const k of ["inset", "width", "height", "left", "top", "transform"]) el.style[k] = "";
      el.style.removeProperty("--map-bearing");
      map.invalidateSize({ pan: true });
      if (dragWasOn) map.dragging.enable();
    }

    /** Rotate the map so a bearing of `deg` (clockwise, screen) is applied; 0 = north-up. */
    function setBearing(deg) {
      const target = Number(deg) || 0;
      if (target === 0) {
        if (bearing !== 0) {
          bearing = 0;
          leaveRotated();
        }
        return;
      }
      const wasFlat = bearing === 0;
      // Take the short way round so 359° → 1° is a 2° step, not a 358° spin.
      const delta = ((((target - bearing) % 360) + 540) % 360) - 180;
      bearing = wasFlat ? target : bearing + delta;
      if (bearing === 0) bearing = 360; // keep "rotated" state distinct from north-up
      if (wasFlat) enterRotated();
      el.style.transform = `rotate(${bearing}deg)`;
      el.style.setProperty("--map-bearing", `${bearing}deg`); // (6)
    }

    // Re-fit whenever the visible box changes size (window resize or a
    // dashboard splitter drag); a no-op while north-up.
    if (window.ResizeObserver) new ResizeObserver(layout).observe(wrap);
    else window.addEventListener("resize", layout);

    return {
      setBearing,
      /** Re-fit after the visible area changes size (pane shown, layout change). */
      relayout: layout,
      getBearing: () => bearing,
    };
  }

  return { attach };
})();
