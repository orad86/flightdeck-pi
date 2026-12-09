/*
 * playback-bar.js — Playback transport / play-bar (ADR-0016)
 * ==========================================================
 * Visible only in Playback mode. Picks a recording (GET /api/playback/logs),
 * loads it (POST /api/mode), and drives it with play/pause/stop + a progress
 * scrubber and a speed selector (POST /api/playback/transport). The bar reflects
 * the `mode.transport` telemetry: elapsed/total, state, and the scrub position.
 */
window.PlaybackBar = (() => {
  let active = false;
  let scrubbing = false; // true while the user drags the scrubber (don't fight it)
  let total = 0;
  let state = "stopped";
  let loadedFile = null;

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
      /* the next /ws push resyncs the bar */
    }
  }
  function transport(action, extra) {
    post("api/playback/transport", Object.assign({ action }, extra || {}));
  }
  // Seconds → "m:ss".
  function clock(seconds) {
    const secs = Math.max(0, Math.round(seconds || 0));
    return `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`;
  }

  // Toggle play/pause OPTIMISTICALLY: flip the local state + button label immediately,
  // then send the command. Otherwise `state` only updates when the next /ws telemetry
  // arrives (~100 ms), so a quick second click re-reads the stale state and re-sends the
  // same action — a no-op that looks like the button froze. Telemetry still corrects it.
  function togglePlay() {
    const next = state === "playing" ? "pause" : "play";
    state = next === "play" ? "playing" : "paused";
    text("pb-play", state === "playing" ? "⏸" : "▶");
    text("pb-pill", state.toUpperCase());
    transport(next);
  }

  function init() {
    const play = byId("pb-play");
    if (play) play.addEventListener("click", togglePlay);
    const stop = byId("pb-stop");
    if (stop) stop.addEventListener("click", () => transport("stop"));
    const file = byId("pb-file");
    if (file) file.addEventListener("change", (e) => loadFile(e.target.value));
    const speed = byId("pb-speed");
    if (speed)
      speed.addEventListener("change", (e) =>
        transport("speed", { speed: Number(e.target.value) }),
      );
    const scrub = byId("pb-scrub");
    if (scrub) {
      scrub.addEventListener("input", () => {
        scrubbing = true;
        text("pb-elapsed", clock(Number(scrub.value)));
      });
      scrub.addEventListener("change", () => {
        scrubbing = false;
        transport("seek", { elapsedS: Number(scrub.value) });
      });
    }
    // Import: a hidden file input opened by the button; the chosen file is streamed to
    // the device, then appears in the picker (auto-selected + loaded).
    const importBtn = byId("pb-import");
    const importInput = byId("pb-import-file");
    if (importBtn && importInput) {
      importBtn.addEventListener("click", () => importInput.click());
      importInput.addEventListener("change", (e) => {
        const picked = e.target.files && e.target.files[0];
        if (picked) importRecording(picked);
        e.target.value = ""; // let the same file be re-imported later
      });
    }
  }

  async function loadFile(name) {
    if (!name) return;
    await post("api/mode", { mode: "playback", file: name });
  }

  async function importRecording(file) {
    const status = byId("pb-import-status");
    const setStatus = (msg) => {
      if (status) status.textContent = msg;
    };
    setStatus(`Importing ${file.name}…`);
    try {
      const res = await fetch("api/playback/recordings/" + encodeURIComponent(file.name), {
        method: "PUT",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      });
      if (!res.ok) {
        const detail = await res.json().catch(() => ({}));
        setStatus(`Import failed (${res.status})${detail.detail ? ": " + detail.detail : ""}`);
        return;
      }
      const { name } = await res.json();
      loadedFile = null; // force refreshLogs to re-list, then select the new file
      await refreshLogs();
      const select = byId("pb-file");
      if (select) select.value = name;
      await loadFile(name);
      setStatus(`Imported ${name}`);
      if (status) window.setTimeout(() => (status.textContent = ""), 4000);
    } catch {
      setStatus("Import failed");
    }
  }

  async function refreshLogs() {
    try {
      const data = await (await fetch("api/playback/logs")).json();
      const logs = data.logs || [];
      const select = byId("pb-file");
      if (select) {
        select.innerHTML = "";
        for (const log of logs) {
          const option = document.createElement("option");
          option.value = log.name;
          option.textContent = log.name;
          select.appendChild(option);
        }
        if (loadedFile) select.value = loadedFile;
      }
      const empty = byId("pb-empty");
      if (empty) empty.hidden = logs.length > 0;
      // Auto-load the first recording so the bar is immediately usable.
      if (logs.length && !loadedFile) loadFile(logs[0].name);
    } catch {
      /* the picker stays empty; the operator can retry by re-entering Playback */
    }
  }

  function onTelemetry(modeBlock) {
    const isPb = ((modeBlock && modeBlock.mode) || "live") === "playback";
    const bar = byId("playback-bar");
    if (bar) bar.hidden = !isPb;
    if (isPb && !active) refreshLogs(); // entering playback → list recordings
    active = isPb;
    const t = isPb ? modeBlock.transport : null;
    if (!t) return;

    state = t.state;
    total = t.totalS || 0;
    loadedFile = t.fileName;
    text("pb-pill", t.state.toUpperCase());
    text("pb-play", t.state === "playing" ? "⏸" : "▶");
    text("pb-total", clock(total));
    const select = byId("pb-file");
    if (select && loadedFile && document.activeElement !== select) select.value = loadedFile;
    const scrub = byId("pb-scrub");
    if (scrub) {
      scrub.max = String(total);
      if (!scrubbing) {
        scrub.value = String(t.elapsedS);
        text("pb-elapsed", clock(t.elapsedS));
      }
    }
  }

  return { init, onTelemetry };
})();
