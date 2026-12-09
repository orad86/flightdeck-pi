/*
 * app.js — boot: initialise every module once the page has loaded
 * =================================================================
 * Calls each module's init(), lays out the dashboard, opens the telemetry
 * socket and starts the device/file polling. Also owns the shared "Export as"
 * dialog used by the map and layers modules.
 *
 * Where the rest went: ws.js (socket + NO DATA flag), status-pane.js (Status
 * pane rendering, controls, REST calls), dashboard.js (split panes).
 */

window.addEventListener("DOMContentLoaded", () => {
  wireControls();
  wireExportPopup();
  MapTab.init();
  ImuTab.init();
  PfdTab.init();
  FlightPlanTab.init();
  ModePanel.init();
  SimPanel.init();
  PlaybackBar.init();
  wireDash(); // after the modules init so first layout can (re)size the map
  connectStatusSocket();

  // Devices + files are not pushed over the socket; poll them (and on load),
  // pausing while the page is hidden.
  refreshDevices();
  refreshFiles();
  pollWhileVisible(refreshDevices, 5000);
  pollWhileVisible(refreshFiles, 5000);
});

/* ============================================================= */
/* Export popup (shared by the track + waypoint share icons)     */
/* ============================================================= */

let exportPick = null; // callback awaiting a format choice

// Open the "Export as" dialog; calls onPick("gpx"|"kml"|"csv") on choice.
function openExportMenu(title, onPick) {
  exportPick = onPick;
  const popup = document.getElementById("export-popup");
  document.getElementById("export-popup-title").textContent = title || "Export as";
  popup.hidden = false;
}
window.openExportMenu = openExportMenu; // map-tab.js + layers.js call this

function wireExportPopup() {
  const popup = document.getElementById("export-popup");
  const close = () => {
    popup.hidden = true;
    exportPick = null;
  };
  popup.querySelectorAll("[data-fmt]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const fmt = btn.dataset.fmt;
      const pick = exportPick;
      close();
      if (pick) pick(fmt);
    });
  });
  popup.querySelector(".modal-cancel").addEventListener("click", close);
  popup.addEventListener("click", (e) => {
    if (e.target === popup) close(); // click the backdrop
  });
}
