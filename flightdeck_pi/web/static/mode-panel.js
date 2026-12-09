/*
 * mode-panel.js — Status-tab operating-mode switcher (ADR-0014)
 * ============================================================
 * The Live / Simulator / Playback segmented control. Clicking a mode POSTs
 * /api/mode; the active mode + hint reflect the `mode` telemetry block. Also
 * hides the Recording card outside Live (Simulator/Playback never log).
 *
 * The Simulator control panel and the Playback play-bar are separate modules
 * (sim-panel.js / playback-bar.js); this one only owns the switcher.
 */
window.ModePanel = (() => {
  const HINTS = {
    live: "",
    simulator: "Not recorded",
    playback: "Not recorded",
  };
  let current = "live";

  function init() {
    document.querySelectorAll(".mode-btn").forEach((btn) => {
      btn.addEventListener("click", () => postMode(btn.dataset.mode));
    });
  }

  async function postMode(mode) {
    if (mode === current) return;
    try {
      await fetch("api/mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode }),
      });
    } catch {
      /* the next /ws push resyncs the switcher with the real mode */
    }
  }

  function onTelemetry(modeBlock) {
    const mode = (modeBlock && modeBlock.mode) || "live";
    current = mode;
    document.querySelectorAll(".mode-btn").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.mode === mode);
    });
    const hint = document.getElementById("mode-hint");
    if (hint) {
      hint.textContent = HINTS[mode] || "";
      hint.hidden = !hint.textContent;
    }
    // Recording is a Live-mode action; hide its card in Simulator/Playback.
    const rec = document.getElementById("rec-card");
    if (rec) rec.hidden = mode !== "live";
  }

  return { init, onTelemetry };
})();
