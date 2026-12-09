/*
 * ws.js — the /ws telemetry socket and stale-data detection
 * =========================================================
 * Reconnects with backoff, hands each valid frame to renderStatus() (status-pane.js),
 * and raises the NO DATA flag on every instrument pane after 2 s without one.
 */

/* ============================================================= */
/* Live status over the WebSocket                                */
/* ============================================================= */

// Reconnect backoff: start quick, back off to a cap so a long outage doesn't
// hammer the server every 2 s. Reset to the floor on a successful message.
const _WS_BACKOFF_MIN_MS = 1000;
const _WS_BACKOFF_MAX_MS = 30000;
let _wsBackoffMs = _WS_BACKOFF_MIN_MS;
let _wsReconnectTimer = null;

// Stale-data detection. A frozen display that still looks live is dangerous in
// flight, so after this long without a valid frame (socket down, server stuck, or
// a frame that isn't valid JSON) every instrument pane shows a red NO DATA flag
// and dims. Starts "fresh" so the first connect gets the same grace period.
const _STALE_AFTER_MS = 2000;
let _lastGoodFrameAt = performance.now();
let _badFrames = 0; // frames dropped because they weren't valid JSON (debugging aid)

function updateNoDataFlag() {
  const stale = performance.now() - _lastGoodFrameAt > _STALE_AFTER_MS;
  document.body.classList.toggle("no-data", stale);
}
setInterval(updateNoDataFlag, 500);

function connectStatusSocket() {
  // Single active socket: cancel any pending reconnect so overlapping timers
  // (e.g. a flapping network) can't spawn multiple parallel sockets.
  if (_wsReconnectTimer !== null) {
    clearTimeout(_wsReconnectTimer);
    _wsReconnectTimer = null;
  }
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${scheme}://${location.host}/ws`);

  socket.addEventListener("message", (event) => {
    _wsBackoffMs = _WS_BACKOFF_MIN_MS; // healthy connection → reset backoff
    let t;
    try {
      t = JSON.parse(event.data);
    } catch {
      _badFrames += 1; // keep the last good picture; the NO DATA flag covers a run of these
      return;
    }
    _lastGoodFrameAt = performance.now();
    updateNoDataFlag();
    // Isolate every consumer: one widget throwing (e.g. the map mid-movement)
    // must never starve the others.
    safe(() => renderStatus(t.status));
    safe(() => renderLogging(t.logging));
    safe(() => renderBroadcast(t.broadcast));
    safe(() => renderConnection(t.connection));
    safe(() => renderAdsb(t));
    safe(() => MapTab.onTelemetry(t.status));
    safe(() => MapTab.onNav(t.nav));
    safe(() => ImuTab.onTelemetry(t));
    safe(() => PfdTab.onTelemetry(t));
    safe(() => FlightPlanTab.onTelemetry(t));
    safe(() => ModePanel.onTelemetry(t.mode));
    safe(() => SimPanel.onTelemetry(t.mode));
    safe(() => PlaybackBar.onTelemetry(t.mode));
    safe(() => {
      if (window.Traffic) Traffic.update(t.adsb, t.status);
    });
    safe(() => {
      if (window.Terrain) Terrain.onTelemetry(t.status);
    });
  });

  socket.addEventListener("close", () => {
    _wsReconnectTimer = setTimeout(connectStatusSocket, _wsBackoffMs);
    _wsBackoffMs = Math.min(_wsBackoffMs * 2, _WS_BACKOFF_MAX_MS); // exponential, capped
  });
  // An error is always followed by a close event, where we reconnect.
  socket.addEventListener("error", () => socket.close());
}
