/*
 * dashboard.js — the split-pane dashboard (ADR-0017)
 * ==================================================
 * Pane visibility, order (drag a header) and widths, persisted in localStorage;
 * tells each module when its pane is shown or hidden.
 */

/* ============================================================= */
/* Dashboard: resizable split panes (ADR-0017)                   */
/* ============================================================= */
//
// Several panes share one screen instead of one-view-at-a-time tabs. The dashbar
// toggles panes on/off; dividers between visible panes resize them. Visibility +
// per-pane width persist in localStorage. Every visible graphical pane is told to
// (re)draw; hidden ones idle — so all panes stay in sync off the single /ws feed.

// The default left→right pane order. The live order lives in dashState.order so the
// operator can rearrange panes (drag a pane header); PANE_ORDER is just the fallback.
const PANE_ORDER = ["status", "map", "pfd", "fpl"];
const DASH_KEY = "dashLayout";
// PFD starts off (it appears only with the IMU); the rest are on by default.
let dashState = loadDashState();

// Reconcile a stored order with the known panes: keep the stored sequence (minus any
// unknown names), then append any panes added since the layout was saved. So a new
// pane always shows up, and a corrupt/partial order can never hide one.
function normalizeOrder(stored) {
  const known = Array.isArray(stored) ? stored.filter((name) => PANE_ORDER.includes(name)) : [];
  const seen = new Set(known);
  return [...known, ...PANE_ORDER.filter((name) => !seen.has(name))];
}

function loadDashState() {
  const dflt = {
    visible: { status: true, map: true, pfd: false, fpl: true },
    grow: {},
  };
  try {
    const raw = JSON.parse(storageGet(DASH_KEY) || "null");
    if (raw && raw.visible) {
      return {
        visible: { ...dflt.visible, ...raw.visible },
        grow: raw.grow || {},
        order: normalizeOrder(raw.order),
      };
    }
  } catch {
    /* corrupt state → fall back to defaults */
  }
  return { ...dflt, order: normalizeOrder(null) };
}
function saveDashState() {
  storageSet(DASH_KEY, JSON.stringify(dashState));
}

// The current pane order (defensively normalized in case older state lacked it).
const paneSequence = () => normalizeOrder(dashState.order);

const paneEl = (name) => document.getElementById("pane-" + name);
// A pane is available only if its toggle is shown (the PFD toggle hides with the IMU).
function paneAvailable(name) {
  const btn = document.querySelector(`.dtoggle[data-pane="${name}"]`);
  return Boolean(btn && !btn.hidden);
}

function wireDash() {
  document.querySelectorAll(".dtoggle").forEach((btn) => {
    btn.addEventListener("click", () =>
      setPaneVisible(btn.dataset.pane, !dashState.visible[btn.dataset.pane]),
    );
  });
  document.querySelectorAll(".pane [data-collapse]").forEach((btn) => {
    const pane = btn.closest(".pane");
    if (pane) btn.addEventListener("click", () => setPaneVisible(pane.dataset.pane, false));
  });
  wirePaneReorder();
  // A DPR/viewport change can mis-size Leaflet; nudge it after the browser settles.
  window.addEventListener("resize", () => MapTab.onShow());
  layoutDash();
}

// Drag a pane by its header to reorder it. HTML5 drag-and-drop on the header (a
// separate element from the splitter's pointer drag, so the two never conflict); on
// drop we splice dashState.order and re-lay out. Persisted like visibility + width.
let dragPane = null;
function wirePaneReorder() {
  PANE_ORDER.forEach((name) => {
    const pane = paneEl(name);
    const head = pane && pane.querySelector(".pane-head");
    if (!head) return;
    head.setAttribute("draggable", "true");
    head.classList.add("pane-grip");
    head.addEventListener("dragstart", (e) => {
      dragPane = name;
      head.classList.add("is-dragging");
      if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
    });
    head.addEventListener("dragend", () => {
      head.classList.remove("is-dragging");
      document
        .querySelectorAll(".pane.drop-target")
        .forEach((target) => target.classList.remove("drop-target"));
      dragPane = null;
    });
    pane.addEventListener("dragover", (e) => {
      if (dragPane && dragPane !== name) {
        e.preventDefault();
        pane.classList.add("drop-target");
      }
    });
    pane.addEventListener("dragleave", () => pane.classList.remove("drop-target"));
    pane.addEventListener("drop", (e) => {
      e.preventDefault();
      pane.classList.remove("drop-target");
      if (dragPane && dragPane !== name) reorderPane(dragPane, name);
    });
  });
}

// Move `from` so it sits immediately before `before` in the order, then re-lay out.
function reorderPane(from, before) {
  const seq = paneSequence().filter((name) => name !== from);
  const at = seq.indexOf(before);
  seq.splice(at < 0 ? seq.length : at, 0, from);
  dashState.order = seq;
  saveDashState();
  layoutDash();
}

function setPaneVisible(name, on) {
  dashState.visible[name] = on;
  saveDashState();
  layoutDash();
}

const visiblePanes = () =>
  paneSequence().filter((name) => dashState.visible[name] && paneAvailable(name));

// Apply visibility + widths, (re)insert dividers, and tell each module whether it
// is now visible so it draws or idles. Idempotent — safe to call on any change.
function layoutDash() {
  const dash = document.getElementById("dash");
  if (!dash) return;
  dash.querySelectorAll(".splitter").forEach((splitter) => splitter.remove());

  // Reflect the operator's chosen order in the DOM: appending each pane in sequence
  // moves it to the end, so after the loop the panes sit left→right in `order`.
  paneSequence().forEach((name) => {
    const pane = paneEl(name);
    if (pane) dash.appendChild(pane);
  });

  paneSequence().forEach((name) => {
    const shown = Boolean(dashState.visible[name] && paneAvailable(name));
    const pane = paneEl(name);
    if (pane) {
      pane.hidden = !shown;
      pane.style.flexGrow = String(dashState.grow[name] || 1);
    }
    const btn = document.querySelector(`.dtoggle[data-pane="${name}"]`);
    if (btn) {
      btn.classList.toggle("is-on", Boolean(dashState.visible[name]));
      btn.setAttribute("aria-pressed", String(Boolean(dashState.visible[name])));
    }
    // Lifecycle: MapTab/PfdTab/FlightPlanTab (re)draw when visible, idle when not.
    if (name === "map" && shown) MapTab.onShow();
    if (name === "pfd") PfdTab[shown ? "onShow" : "onHide"]();
    if (name === "fpl") FlightPlanTab[shown ? "onShow" : "onHide"]();
  });

  // A divider between each pair of consecutive visible panes.
  const vis = visiblePanes();
  for (let i = 0; i < vis.length - 1; i++) {
    const splitter = document.createElement("div");
    splitter.className = "splitter";
    splitter.dataset.left = vis[i];
    splitter.dataset.right = vis[i + 1];
    wireSplitter(splitter);
    const left = paneEl(vis[i]);
    if (left) left.after(splitter);
  }
}

// Drag a divider: transfer width between its two neighbours only (their grow sum
// is held constant, so the other panes don't move). Widths persist per pane.
function wireSplitter(splitter) {
  splitter.addEventListener("pointerdown", (e) => {
    const leftEl = paneEl(splitter.dataset.left);
    const rightEl = paneEl(splitter.dataset.right);
    if (!leftEl || !rightEl) return;
    const startX = e.clientX;
    const lw = leftEl.offsetWidth;
    const rw = rightEl.offsetWidth;
    const sumG =
      (parseFloat(leftEl.style.flexGrow) || 1) + (parseFloat(rightEl.style.flexGrow) || 1);
    const sumW = lw + rw;
    const MIN = 140;
    const touchesMap = splitter.dataset.left === "map" || splitter.dataset.right === "map";
    splitter.classList.add("is-dragging");
    splitter.setPointerCapture(e.pointerId);

    const onMove = (ev) => {
      const np = Math.max(MIN, Math.min(sumW - MIN, lw + (ev.clientX - startX)));
      const nn = sumW - np;
      const lg = (sumG * np) / sumW;
      const rg = (sumG * nn) / sumW;
      leftEl.style.flexGrow = String(lg);
      rightEl.style.flexGrow = String(rg);
      dashState.grow[splitter.dataset.left] = lg;
      dashState.grow[splitter.dataset.right] = rg;
      if (touchesMap) MapTab.onShow();
    };
    const onUp = () => {
      splitter.classList.remove("is-dragging");
      splitter.removeEventListener("pointermove", onMove);
      splitter.removeEventListener("pointerup", onUp);
      saveDashState();
      MapTab.onShow();
    };
    splitter.addEventListener("pointermove", onMove);
    splitter.addEventListener("pointerup", onUp);
    e.preventDefault();
  });
}
