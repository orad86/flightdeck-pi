/*
 * status-pane.js — the Status pane: sensor boxes, recording card, file table
 * ==========================================================================
 * Renders each /ws frame (renderStatus), wires the operator controls
 * (Start/Stop, device, delete) and calls the REST endpoints behind them.
 */

let recording = false; // mirror of the latest recording state, for the button
let activeFile = null; // the file being recorded now: its delete button is disabled

/* ============================================================= */
/* Rendering                                                     */
/* ============================================================= */

function renderStatus(status) {
  // ALT / GS / TRK are shown on the PFD tapes and the Map HUD (each datum once),
  // so the GPS box carries only the position/quality detail.
  setText("val-time", formatTime(status.timeUtc));
  setText("val-lat", formatDegrees(status.latitude));
  setText("val-lon", formatDegrees(status.longitude));
  setText("val-pdop", status.pdop == null ? "—" : status.pdop.toFixed(1));
  setText("val-sats-use", String(status.satsInUse ?? 0));
  setText("val-sats-track", String(status.satsTracked ?? 0));

  // The GPS box header pill is the single fix indicator: quality when fixed,
  // "NO FIX" otherwise (no separate header sticker).
  const fix = Boolean(status.hasFix);
  const fixq = document.getElementById("fixq-pill");
  if (fixq) {
    fixq.textContent = fix ? (status.fixQuality ?? "FIX") : "NO FIX";
    fixq.classList.toggle("is-good", fix);
  }
}

function renderLogging(log) {
  recording = Boolean(log.recording);

  const btn = document.getElementById("rec-btn");
  btn.classList.toggle("is-rec", recording);
  btn.setAttribute("aria-pressed", String(recording));
  setText("rec-btn-label", recording ? "Stop recording" : "Start recording");

  // FAIL while the disk refuses writes, so the pill never claims REC falsely.
  setPill("rec-state-pill", recording, log.writeFailing ? "FAIL" : "REC", "IDLE");
  renderRecordingAlert(log);
  activeFile = recording ? (log.fileName ?? null) : null;

  setText("val-recfile", log.fileName ?? "—");
  setText("val-bytes", formatBytes(log.bytesLogged));
  setText("val-lastwrite", log.lastWriteUtc ? formatTime(log.lastWriteUtc) : "—");

  // Reflect the selected device unless the user is mid-selection.
  const select = document.getElementById("device-select");
  if (document.activeElement !== select && log.device) select.value = log.device;
  const imuLogSelect = document.getElementById("imu-log-mode");
  if (document.activeElement !== imuLogSelect && log.imuLogMode) {
    imuLogSelect.value = log.imuLogMode;
  }

  // Frame the map green while recording, red while stopped.
  const mapWrap = document.querySelector(".map-wrap");
  if (mapWrap) {
    mapWrap.classList.toggle("rec-on", recording);
    mapWrap.classList.toggle("rec-off", !recording);
  }
}

// Storage-failure alert on the Recording card (ADR-0039). Red while the disk
// refuses writes; amber after the logger moved off a failed USB drive. Lost
// lines are always shown once there are any.
function renderRecordingAlert(log) {
  const alert = document.getElementById("rec-alert");
  if (!alert) return;
  const parts = [];
  let level = "";
  if (log.writeFailing) {
    parts.push("NOT RECORDING · disk write failing");
    level = "is-fail";
  } else if (log.fellBackToInternal) {
    parts.push("USB failed · recording to internal SD");
    level = "is-caution";
  }
  if (log.linesLost > 0) {
    parts.push(`${log.linesLost} lines lost`);
    level = level || "is-fail";
  }
  alert.hidden = parts.length === 0;
  alert.textContent = parts.join(" · ");
  alert.className = `rec-alert ${level}`;
}

// The .pchr twin of the active .nmea file is being written too (IMU separate mode).
function isActiveFile(name) {
  if (!activeFile) return false;
  const stem = (fileName) => fileName.replace(/\.[^.]+$/, "");
  return stem(name) === stem(activeFile);
}

function renderBroadcast(broadcast) {
  setText("client-count", String(broadcast?.clients ?? 0));
}

// Show one sensor box per connected sensor; hide the box entirely when its
// sensor is not connected (so the field operator never sees stale/fake data).
function renderConnection(conn) {
  const links = conn || {};
  toggleSensor("sensor-gps", links.gps);
  toggleSensor("sensor-imu", links.imu);
  toggleSensor("sensor-adsb", links.adsb);

  // The PFD pane is an attitude display, so its toggle exists only while the IMU
  // is connected; layoutDash treats it as unavailable when the toggle is hidden,
  // so losing the IMU also removes the pane (the operator is never stranded).
  const pfdToggle = document.querySelector('.dtoggle[data-pane="pfd"]');
  if (pfdToggle && pfdToggle.hidden === Boolean(links.imu)) {
    pfdToggle.hidden = !links.imu;
    layoutDash();
  }

  const anyConnected = Boolean(links.gps || links.imu || links.adsb);
  const empty = document.getElementById("sensors-empty");
  if (empty) empty.hidden = anyConnected;
}

function toggleSensor(id, on) {
  const el = document.getElementById(id);
  if (el) el.hidden = !on;
}

// ADS-B traffic table + the ADS-B box's count pill. One row per active target,
// sorted by range when we have an ownship GPS fix (else by altitude). Range and
// bearing are relative to the ownship fix and show "—" when there is no fix.
function renderAdsb(t) {
  const list = (t.adsb && t.adsb.aircraft) || [];
  const count = list.length;
  const pill = document.getElementById("adsb-pill");
  if (pill) pill.textContent = `${count} TFC`;

  const body = document.getElementById("adsb-rows");
  if (!body) return;

  const ownStatus = t.status || {};
  const haveOwn = Boolean(
    ownStatus.hasFix && ownStatus.latitude != null && ownStatus.longitude != null,
  );

  const rows = list.map((aircraft) => {
    const positioned = haveOwn && aircraft.lat != null && aircraft.lon != null;
    return {
      aircraft,
      rng: positioned
        ? haversineNm(ownStatus.latitude, ownStatus.longitude, aircraft.lat, aircraft.lon)
        : null,
      brg: positioned
        ? bearingDeg(ownStatus.latitude, ownStatus.longitude, aircraft.lat, aircraft.lon)
        : null,
    };
  });
  // Nearest first when ranges are known; otherwise highest altitude first.
  rows.sort((x, y) => {
    if (x.rng != null && y.rng != null) return x.rng - y.rng;
    return (y.a.altFt ?? -Infinity) - (x.a.altFt ?? -Infinity);
  });

  body.innerHTML = "";
  for (const { aircraft, rng, brg } of rows) {
    const tr = document.createElement("tr");
    tr.innerHTML =
      `<td>${esc(aircraft.flight || aircraft.hex.toUpperCase())}</td>` +
      `<td class="num">${aircraft.altFt == null ? "—" : Math.round(aircraft.altFt).toLocaleString()}</td>` +
      `<td class="num">${aircraft.gsKn == null ? "—" : Math.round(aircraft.gsKn)}</td>` +
      `<td class="num">${aircraft.trackDeg == null ? "—" : pad3(Math.round(aircraft.trackDeg) % 360)}</td>` +
      `<td>${esc(aircraft.squawk || "—")}</td>` +
      `<td class="num">${rng == null ? "—" : rng.toFixed(1)}</td>` +
      `<td class="num">${brg == null ? "—" : pad3(Math.round(brg) % 360)}</td>`;
    body.appendChild(tr);
  }

  const empty = document.getElementById("adsb-empty");
  if (empty) empty.hidden = count > 0;
}

// `esc()` — HTML-escape untrusted strings (callsign/squawk come off the air)
// before innerHTML — is a shared global defined in util.js.

function renderFiles(files) {
  const body = document.getElementById("files-body");
  body.innerHTML = "";
  for (const file of files) {
    // Escape the filename in every sink (text, attribute) — same discipline as
    // every other innerHTML interpolation here. Server-generated today, but a
    // name with < or " must never break out of the markup or the delete action.
    const name = esc(file.name);
    const active = isActiveFile(file.name);
    const row = document.createElement("tr");
    row.innerHTML = `
      <td>${name}</td>
      <td class="num">${formatBytes(file.sizeBytes)}</td>
      <td>${formatTime(file.modifiedUtc)}</td>
      <td class="actions-col">
        <div class="row-actions">
          <a class="icon-act" href="api/files/${encodeURIComponent(file.name)}" download
             title="Download" aria-label="Download ${name}">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 V15 M7 11 L12 16 L17 11 M5 20 H19"/></svg>
          </a>
          <button class="icon-act danger" data-action="delete" data-name="${name}"
                  data-size="${esc(formatBytes(file.sizeBytes))}" ${active ? "disabled" : ""}
                  title="${active ? "Recording in progress" : "Delete"}" aria-label="Delete ${name}">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 7 H19 M9 7 V5 H15 V7 M7 7 L8 20 H16 L17 7"/></svg>
          </button>
        </div>
      </td>`;
    body.appendChild(row);
  }
}

function renderDevices(devices, selected) {
  const select = document.getElementById("device-select");
  const signature = devices.map((dev) => `${dev.id}:${dev.available}`).join(",");
  if (select.dataset.builtFor === signature) return;

  select.innerHTML = "";
  for (const device of devices) {
    const option = document.createElement("option");
    option.value = device.id;
    option.textContent = device.available ? device.label : `${device.label} (unavailable)`;
    option.disabled = !device.available;
    select.appendChild(option);
  }
  if (selected) select.value = selected;
  select.dataset.builtFor = signature;
}

/* ============================================================= */
/* Controls (operator actions → backend)                         */
/* ============================================================= */

function wireControls() {
  // Start/Stop recording. Start opens a new file; Stop closes it.
  document.getElementById("rec-btn").addEventListener("click", () => {
    postLogging({ enabled: !recording });
  });

  document.getElementById("device-select").addEventListener("change", (e) => {
    postLogging({ device: e.target.value });
  });

  // IMU log mode: one .nmea file, or a .pchr twin. A server setting; the next
  // telemetry frame reflects what the server applied.
  document.getElementById("imu-log-mode").addEventListener("change", (e) => {
    postLogging({ imuLogMode: e.target.value });
  });

  document.getElementById("files-body").addEventListener("click", (e) => {
    const button = e.target.closest("button[data-action]");
    if (!button) return;
    const { name, size } = button.dataset;
    if (confirm(`Delete ${name} (${size})?\nThis can't be undone.`)) deleteFile(name);
  });
}

/* ============================================================= */
/* REST calls                                                    */
/* ============================================================= */

async function refreshDevices() {
  try {
    const data = await fetchJson("api/devices");
    const current = document.getElementById("device-select").value;
    renderDevices(data.devices, current);
  } catch {
    /* transient; the next poll retries */
  }
}

async function refreshFiles() {
  try {
    const data = await fetchJson("api/files");
    renderFiles(data.files);
  } catch {
    /* transient; the next poll retries */
  }
}

async function postLogging(update) {
  try {
    await fetch("api/logging", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(update),
    });
  } catch {
    /* the next WebSocket push will resync the UI with the real state */
  }
}

async function deleteFile(name) {
  try {
    const response = await fetch(`api/files/${encodeURIComponent(name)}`, { method: "DELETE" });
    if (response.status === 409) alert("Stop recording before deleting this file.");
    refreshFiles();
  } catch {
    /* ignore; the file list refreshes on its timer */
  }
}

async function fetchJson(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url} -> ${response.status}`);
  return response.json();
}

/* ============================================================= */
/* Formatting + DOM helpers                                      */
/* ============================================================= */

function setText(id, text) {
  const el = document.getElementById(id);
  if (el) el.textContent = text;
}

function setPill(id, on, onLabel, offLabel) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = on ? onLabel : offLabel;
  el.classList.toggle("is-rec", on);
}

function formatDegrees(value) {
  return value == null ? "—" : `${value.toFixed(6)}°`;
}

function formatTime(value) {
  if (!value) return "—";
  // ISO-8601 "2026-06-28T07:59:10Z" → "2026-06-28 07:59:10"
  return value
    .replace("T", " ")
    .replace(/Z$/, "")
    .replace(/\.\d+$/, "");
}

function formatBytes(bytes) {
  if (bytes == null) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return unit === 0 ? `${value} ${units[unit]}` : `${value.toFixed(1)} ${units[unit]}`;
}

function pad3(value) {
  return String(value).padStart(3, "0");
}
