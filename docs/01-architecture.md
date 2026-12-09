# 01 · Architecture

This is the map a new maintainer should read first. It explains the moving
parts, the threading model, and — most usefully — how a single NMEA sentence
travels from the receiver all the way to disk, to a nav app, and to the screen.

## The big picture

```
                 USB (CDC-ACM, /dev/ttyACM0)
   u-blox F9P  ───────────────────────────►  SerialReader thread
                                                 │ frames "$...\r\n"
        ┌────────────────────────────────────────┼─────────────────────────────┐
        ▼ raw_log_queue (unbounded)               ▼ broadcast_queue (bounded)    ▼ parse
   Logger thread                            Broadcaster (TCP :10110)       update AppState
   writes session file to                   fan-out to N nav-app clients,  (shared snapshot
   internal/external device,                drop-oldest per client          for the web UI)
   fsync; new file per Start (ADR-0005)

   ── Web layer (asyncio, OFF the data path) ─────────────────────────────────────
   FastAPI + Uvicorn:  REST + WebSocket reading AppState.snapshot();
                       serves the static frontend (Leaflet + offline tiles);
                       logging on/off + device commands via a thread-safe path.

   ── OS layer ───────────────────────────────────────────────────────────────────
   NetworkManager access point (SSID + WPA2, gateway 192.168.4.1, DHCP);
   systemd runs the app; it binds web :8080 and NMEA TCP :10110.
```

## Why two worlds: threads vs. asyncio

The **data path** (serial → log/broadcast) is plain threads and `queue.Queue`.
It is simple to reason about under backpressure and isolates failures: one
worker dying cannot wedge another. The **web layer** is asyncio (FastAPI), which
is the natural fit for many concurrent HTTP/WebSocket clients — but it never
touches the data path except by reading an immutable snapshot. See
[ADR-0001](adr/0001-threads-not-asyncio.md) and
[ADR-0004](adr/0004-fastapi-off-the-data-path.md).

## The threads (data path)

| Thread | Job | Key rule |
| --- | --- | --- |
| **SerialReader** | Open the F9P, frame NMEA, fan bytes out, parse for status | Reconnect with backoff; detect a stale stream |
| **Logger** | Drain `raw_log_queue` to the session file | Never blocks, never drops; last thread to stop |
| **Broadcaster** | TCP server on :10110, fan-out to nav apps | Bounded per-client buffer, drop-oldest, count drops |
| **ImuSerialReader** | Open the UM7, log raw, parse `$PCHRA`/`$PCHRR`, optionally run GPS-aided attitude fusion | Optional (`imu_serial.enabled`); same reconnect/stale rules; fusion is **display-only, reads GPS read-only** (ADR-0008) |
| **AdsbReader** | Poll dump1090 `aircraft.json` for traffic | Optional (`adsb.enabled`); **display-only, off the data path, never logged** (ADR-0007) |
| **Watchdog** | Watch the Logger's heartbeat and every worker's liveness | `EVT_WORKER_STALL` if the Logger wedges (e.g. a hung `fsync`); `EVT_WORKER_DIED` if a worker ends unasked. A dead GNSS reader, logger or broadcaster makes the process exit (code 70) for systemd to restart it (ADR-0039); off the data path |

The **Logger** also runs a periodic **health check** (every few seconds): it
emits `EVT_DISK_LOW`/`EVT_DISK_CRIT` when free space on the active device falls
below the configured thresholds, and `EVT_LOGGER_BACKLOG` when the unbounded
`raw_log_queue` grows past `logging.backlog_warn` — the early warning that the
disk can't keep up before memory is exhausted. All such events are rate-limited,
and all logging goes through a non-blocking `QueueHandler` so a slow log sink can
never stall a data-path thread.

Per-sensor **connection** is derived from data *freshness*, not just port state:
GPS = port open AND recent bytes; IMU = a recent valid `$PCHRA`; ADS-B = a recent
successful poll. The snapshot carries each sensor's last-rx timestamp; the web
layer turns these into `connection.{gps,imu,adsb}`, and the UI shows a sensor's
box only while it is connected.

### Optional: GPS-aided attitude fusion (ADR-0008)

An unaided MEMS AHRS like the UM7 references gravity from its accelerometer, so in
flight its roll/pitch are wrong under sustained acceleration (coordinated turns
under-read bank; takeoff reads false nose-up). When `imu_fusion.enabled` is set,
the **ImuSerialReader** additionally folds the UM7 attitude + body gyro rates
(`$PCHRR`) and a cached, **read-only** GPS snapshot through two pure modules —
`gps_kinematics` (GPS → NED velocity/acceleration) and `ahrs_fusion` (a `math`-only
complementary filter) — to cancel that error and publish a fused `AhrsState`. The
UI shows a `FUSED` / `DEGRADED` / `UNAIDED` pill so the operator knows when to
trust it; this is a situational-awareness aid, **not a certified instrument**.
Crucially the fusion only *reads* GPS (via `AppState.gnss_snapshot()`) and never
touches logging or broadcast, so it cannot affect recording integrity. Off by
default, the IMU display behaves exactly as before.

## The invariants (do not break these)

1. **Logger never blocks, never drops.** `raw_log_queue` is unbounded; raw NMEA
   reaches disk *before* parsing or filtering. A slow disk grows memory (and
   raises a disk event) rather than losing data. A failing disk doesn't end the
   thread: lines wait in a bounded retry buffer, and a failed USB drive falls back
   to the internal SD (ADR-0039).
2. **Broadcast may drop, but counts every drop.** Nav apps need a *fresh* fix.
3. **Parser is pure.** No I/O, no globals; a parser bug can never wedge a queue.
4. **Web is read-only on the data path.** `AppState.snapshot()` is the only read
   API; control actions go through a thread-safe command path.

## How one NMEA sentence flows end to end

Trace `$GNGGA,...*4F\r\n` from the receiver:

1. **Arrive.** The F9P writes the bytes to the USB serial device. The
   **SerialReader** thread reads a chunk and frames complete sentences on
   `$ … \r\n` boundaries.
2. **Log first (integrity).** The raw sentence is put on the **unbounded**
   `raw_log_queue` *before* any validation — so nothing we do downstream can
   cost us the record. The **Logger** thread appends it to today's
   `YYYY-MM-DD.nmea`, periodically `fsync`-ing.
3. **Broadcast (freshness).** The sentence is also offered to the **bounded**
   `broadcast_queue`. The **Broadcaster** fans it out to every connected nav
   app over TCP :10110. If a client is slow and its buffer is full, the oldest
   queued sentence is dropped and a counter is incremented.
4. **Update status (display).** The SerialReader parses fix-relevant sentences
   (GGA/GSA/GSV/RMC/VTG…) and updates the shared state through
   `state.gnss.apply_nmea()` (position, PDOP,
   sats, and GNSS-derived ground speed + course over ground from RMC/VTG…).
5. **Show it.** The FastAPI WebSocket periodically calls `AppState.snapshot()`
   and pushes a consistent copy to the browser (`web.refresh_hz`, default 10 Hz —
   this paces every pane's rendering). The four **panes** of the split dashboard
   (ADR-0017) all read that one feed: **Status** refreshes the per-sensor readouts
   and recording controls; **Map** moves the ownship, vector trend, track, active
   route, and the traffic/terrain layers; **PFD** (shown only while the IMU is
   connected) animates the EADI attitude director and EHSI compass/HSI with the
   flight-plan CDI + VNAV needles; **FPL** shows the active route legs. All are
   served fully offline (vendored Leaflet, fonts, basemap tiles fetched at setup).

The logging and broadcast steps are independent: a problem in one never stalls
the other, and neither can be stalled by the web layer.

## Web-layer features (all OFF the data path)

Everything below is served by the FastAPI app and driven by the same `/ws`
telemetry. By construction none of it can affect logging or broadcast: features
either read `AppState.snapshot()` (display) or mutate web/nav-owned state through
the same thread-safe command path as recording control (ADR-0004/0007/0011). Each
has its own doc and ADR; this table is the orientation map.

| Feature | Where it lives | Doc / ADR |
| --- | --- | --- |
| **Split-dashboard UI** (Status / Map / PFD / FPL panes) | `web/static/` (`app.js` boot, `dashboard.js` panes + `*-tab.js`/panel modules) | ADR-0017 |
| **Moving map + charts + overlays + layers** | `map-tab.js`, `layers.js`, `overlays.js` | [30-map-and-charts.md](30-map-and-charts.md) · ADR-0003/0006 |
| **Flight-plan navigation** (FMS route, CDI/VNAV, Direct-To, OBS, ILS approach) | `navigation.py` (+ `geodesy.py`, `nav_model.py`), `navdb.py`, `routes.py` (pure) + `flightplan-tab.js`, `pfd-tab.js`/`pfd-draw.js` | [40-flight-plan.md](40-flight-plan.md) · ADR-0009/0010/0012/0013 |
| **Operating modes** (Live / Simulator / Playback) | `mode_controller.py`, `sim/`, `playback/`, `ingest.py` + `mode-panel.js`, `sim-panel.js`, `playback-bar.js` | [50-operating-modes.md](50-operating-modes.md) · ADR-0014/0015/0016 |
| **Terrain awareness (TAWS-style) + TCAS traffic advisory** | `terrain.js`, `traffic.js`, `alerts.js` (client-side; DEM/audio built off-device) | [60-terrain-and-tcas.md](60-terrain-and-tcas.md) · ADR-0018/0019 |
| **GPS-aided attitude fusion** | `ahrs_fusion.py`, `gps_kinematics.py` (pure), run inside `imu_serial_reader` | ADR-0008 |

The operating-mode layer is the only one that feeds the *display* from a source
other than the F9P: `ModeController` pauses the live readers and lets the
Simulator or Playback engine publish synthetic state via `ingest.py` — it still
never writes to the log queue or the broadcaster.

## Module map (data path → state → web)

- **Pure models / math (no I/O):** `parser`, `nmea_model`, `imu_model`,
  `adsb_model`, `gps_kinematics`, `ahrs_fusion`, `navigation` (logic; re-exports
  the route types from `nav_model` and the great-circle maths from `geodesy`),
  `navdb`, `routes`.
- **Shared state:** `app_state` (the rendezvous: `AppState` + `snapshot()`), a thin
  facade over six per-area stores in `state/` that share one lock (ADR-0042):
  `state.gnss`, `state.broadcast`, `state.recording`, `state.sensors`, `state.nav`,
  `state.modes`. Writers call the store for their area, e.g.
  `state.recording.start()`; readers only ever use `snapshot()`.
- **Thread workers (`StoppableThread` + `Watchdog`, in `threads.py`):**
  `serial_reader`, `logger`, `broadcaster`, and the optional `imu_serial_reader`,
  `imu_logger`, `adsb_reader`. Serial factories: `serial_port`, `imu_serial_port`.
- **Operating modes (off the data path):** `mode_controller`, `sim/` (engine +
  kinematics + NMEA encode), `playback/` (engine + index + transport), `ingest`.
- **Web (off the data path):** `web/app.py` (REST + WebSocket), `web/serializers/`
  (pure snapshot → JSON, one module per state area), `storage`, `config/`
  (`schema.py` dataclasses + `loader.py`), `events`; `main.py` wires it all
  together via the app lifespan.
- **Frontend (`web/static/`):** `app.js` boot + `ws.js`/`status-pane.js`/
  `dashboard.js` shell, per-pane/feature modules, shared `util.js`/`geo.js`/
  `export-formats.js`, and `css/*.css` per pane (ADR-0044); served fully offline. **Deployment:** `scripts/*.sh`, `deploy/*` systemd units.

The appliance is complete end to end: GNSS serial → log/broadcast → web UI, with
optional IMU + ADS-B and the flight-plan/simulator/playback/terrain/TCAS features
feeding the same UI, running as a service behind the Pi's own access point.
