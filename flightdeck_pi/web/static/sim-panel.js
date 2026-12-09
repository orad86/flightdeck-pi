/*
 * sim-panel.js — Simulator control panel (ADR-0015)
 * =================================================
 * Visible only in Simulator mode. Shows the simulated aircraft's live readout
 * (from the `mode.sim` telemetry) and lets the operator hand-fly it via sliders
 * or the keyboard (← → turn · ↑ ↓ climb · + − speed · 0 level). Commands POST to
 * /api/sim/controls (partial, merged server-side).
 */
window.SimPanel = (() => {
  let active = false;

  // (sliderId, labelId, controls key, keyboard step)
  const SLIDERS = [
    { slider: "sim-turn", label: "sim-turn-v", key: "turnRateDps", step: 1 },
    { slider: "sim-spd", label: "sim-spd-v", key: "airspeedKn", step: 5 },
    { slider: "sim-vsi", label: "sim-vsi-v", key: "verticalSpeedFpm", step: 100 },
  ];

  function byId(id) {
    return document.getElementById(id);
  }
  function text(id, value) {
    const el = byId(id);
    if (el) el.textContent = value;
  }
  async function post(url, body) {
    try {
      await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
    } catch {
      /* the next /ws push resyncs the readout */
    }
  }

  function init() {
    for (const spec of SLIDERS) {
      const slider = byId(spec.slider);
      if (!slider) continue;
      slider.addEventListener("input", () => text(spec.label, slider.value));
      slider.addEventListener("change", () =>
        post("api/sim/controls", { [spec.key]: Number(slider.value) }),
      );
    }
    const level = byId("sim-level");
    if (level) level.addEventListener("click", () => setSlider(SLIDERS[0], 0, true));
    const reset = byId("sim-reset");
    if (reset) reset.addEventListener("click", () => post("api/sim/reset", {}));
    document.addEventListener("keydown", onKey);
    initDrag();
  }

  // Make the floating panel draggable by its header, with a minimise toggle. The
  // position is best-effort persisted so it reopens where the operator left it.
  function initDrag() {
    const panel = byId("sim-panel");
    const head = byId("sim-float-head");
    const min = byId("sim-min");
    if (!panel || !head) return;
    try {
      const pos = JSON.parse(localStorage.getItem("simPanelPos") || "null");
      if (pos && typeof pos.left === "number") {
        panel.style.left = pos.left + "px";
        panel.style.top = pos.top + "px";
        panel.style.right = "auto";
      }
    } catch {
      /* best-effort */
    }
    let dragging = false,
      sx = 0,
      sy = 0,
      sl = 0,
      st = 0;
    head.addEventListener("pointerdown", (e) => {
      if (e.target.closest("#sim-min")) return; // the minimise button isn't a drag handle
      dragging = true;
      const rect = panel.getBoundingClientRect();
      sl = rect.left;
      st = rect.top;
      sx = e.clientX;
      sy = e.clientY;
      panel.style.left = sl + "px";
      panel.style.top = st + "px";
      panel.style.right = "auto";
      head.setPointerCapture(e.pointerId);
      e.preventDefault();
    });
    head.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const left = Math.max(0, Math.min(window.innerWidth - 40, sl + (e.clientX - sx)));
      const top = Math.max(0, Math.min(window.innerHeight - 40, st + (e.clientY - sy)));
      panel.style.left = left + "px";
      panel.style.top = top + "px";
    });
    const end = () => {
      if (!dragging) return;
      dragging = false;
      const rect = panel.getBoundingClientRect();
      try {
        localStorage.setItem("simPanelPos", JSON.stringify({ left: rect.left, top: rect.top }));
      } catch {
        /* best-effort */
      }
    };
    head.addEventListener("pointerup", end);
    head.addEventListener("pointercancel", end);
    if (min) min.addEventListener("click", () => panel.classList.toggle("is-min"));
  }

  function setSlider(spec, value, send) {
    const slider = byId(spec.slider);
    if (!slider) return;
    const clamped = Math.max(Number(slider.min), Math.min(Number(slider.max), value));
    slider.value = String(clamped);
    text(spec.label, clamped);
    if (send) post("api/sim/controls", { [spec.key]: clamped });
  }

  function nudge(spec, delta) {
    const slider = byId(spec.slider);
    if (slider) setSlider(spec, Number(slider.value) + delta, true);
  }

  function onKey(e) {
    if (!active) return;
    const tag = (e.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "select" || tag === "textarea" || e.target.isContentEditable) {
      return; // let a focused control handle its own keys
    }
    const [turn, spd, vsi] = SLIDERS;
    let handled = true;
    switch (e.key) {
      case "ArrowRight":
        nudge(turn, turn.step);
        break;
      case "ArrowLeft":
        nudge(turn, -turn.step);
        break;
      case "ArrowUp":
        nudge(vsi, vsi.step);
        break;
      case "ArrowDown":
        nudge(vsi, -vsi.step);
        break;
      case "+":
      case "=":
        nudge(spd, spd.step);
        break;
      case "-":
      case "_":
        nudge(spd, -spd.step);
        break;
      case "0":
        setSlider(turn, 0, true);
        break;
      default:
        handled = false;
    }
    if (handled) e.preventDefault();
  }

  async function seed() {
    try {
      const controls = await (await fetch("api/sim/controls")).json();
      setSlider(SLIDERS[0], controls.turnRateDps ?? 0, false);
      setSlider(SLIDERS[1], controls.airspeedKn ?? 120, false);
      setSlider(SLIDERS[2], controls.verticalSpeedFpm ?? 0, false);
    } catch {
      /* keep the slider defaults */
    }
  }

  function fmt(value) {
    return value == null ? "—" : String(Math.round(value));
  }

  function onTelemetry(modeBlock) {
    const isSim = ((modeBlock && modeBlock.mode) || "live") === "simulator";
    const panel = byId("sim-panel");
    if (panel) panel.hidden = !isSim;
    if (isSim && !active) seed(); // entering simulator → seed sliders from the server
    active = isSim;
    const sim = isSim ? modeBlock.sim : null;
    if (!sim) return;
    text("sim-hdg", fmt(sim.headingDeg));
    text("sim-gs", fmt(sim.groundSpeedKn));
    text("sim-alt", sim.altFt == null ? "—" : Math.round(sim.altFt).toLocaleString());
    text("sim-vs", fmt(sim.verticalSpeedFpm));
    text("sim-bank", fmt(sim.bankDeg));
    text("sim-pitch", fmt(sim.pitchDeg));
  }

  return { init, onTelemetry };
})();
