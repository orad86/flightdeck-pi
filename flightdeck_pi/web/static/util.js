/*
 * util.js — tiny shared frontend helpers, loaded before every other module.
 * =========================================================================
 * Vanilla, no build step: this file is a plain <script> loaded first, so the
 * functions below are globals every other module (app.js, layers.js, …) can use.
 *
 * Consolidated here so there is ONE HTML-escaping implementation instead of the
 * five near-identical copies the modules used to each carry — a single place to
 * audit, and no risk of one copy drifting out of sync (a security hazard).
 */

// Escape untrusted strings before inserting them into innerHTML. Covers all five
// HTML-significant characters — including both quote styles — so it is safe for
// element *text* and *attribute values* alike. Any value that ultimately comes
// from the server (navdb idents, route names, ADS-B callsigns, GPX/waypoint
// names) must pass through this before it reaches innerHTML.
function esc(text) {
  // null/undefined render as empty, never as the words "null"/"undefined".
  return String(text ?? "").replace(
    /[&<>"']/g,
    (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch],
  );
}

// XML text escaping for the GPX/KML export builders. HTML entity escaping is a
// valid superset for XML text/attribute content, so it shares one implementation.
function escXml(text) {
  return esc(text);
}

// Run fn every intervalMs, but only while the page is visible. An iPad left with
// its screen off (or the tab in the background) then stops polling the Pi, which
// saves its CPU for recording. Coming back runs fn at once, so nothing looks stale.
// Returns a function that stops the polling for good.
function pollWhileVisible(fn, intervalMs) {
  let timer = null;
  const start = () => {
    if (timer === null) timer = setInterval(fn, intervalMs);
  };
  const stop = () => {
    if (timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  };
  const onVisibilityChange = () => {
    if (document.hidden) {
      stop();
    } else {
      fn();
      start();
    }
  };
  document.addEventListener("visibilitychange", onVisibilityChange);
  if (!document.hidden) start();
  return () => {
    stop();
    document.removeEventListener("visibilitychange", onVisibilityChange);
  };
}

// localStorage can throw (private mode / disabled / quota). Treat persistence as
// best-effort so a storage failure never breaks a control.
function storageGet(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function storageSet(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* ignore: persistence is best-effort */
  }
}

// Run a render step, swallowing (but logging) any error so a single bad frame
// or one widget's bug can't freeze the rest of the live UI.
function safe(fn) {
  try {
    fn();
  } catch (err) {
    console.error("telemetry render error:", err);
  }
}

// Save text as a file download (exports from the map, layers and FPL panes).
function download(filename, text, mime = "application/json") {
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
